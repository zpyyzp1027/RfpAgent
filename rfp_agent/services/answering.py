"""Shared RFP answer pipeline used by CLI and Web entry points."""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from rfp_agent.config import AppConfig
from rfp_agent.engine.confidence import compute_confidence
from rfp_agent.engine.llm_engine import DEFAULT_MODEL, create_llm
from rfp_agent.engine.matcher import Matcher
from rfp_agent.kb.store import KnowledgeStore
from rfp_agent.kb.vector_store import VectorStore
from rfp_agent.models import CaseRecord, MatchLevel, MatchResult
from rfp_agent.output.excel_writer import ExcelWriter
from rfp_agent.output.report import generate_report
from rfp_agent.output.word_writer import WordWriter
from rfp_agent.parser.factory import (
    RfpParser,
    create_parser,
    parser_column_map,
    parser_header_row,
)
from rfp_agent.parser.normalizer import normalize_case_id
from rfp_agent.parser.template_loader import TemplateConfig


PipelineEvent = Callable[[str, dict], None]


@dataclass
class ParsedDocument:
    parser: RfpParser
    cases: list[CaseRecord]
    header_row: int
    column_map: dict


@dataclass
class AnswerArtifacts:
    answered_path: Path
    report_path: Path
    diff_path: Optional[Path] = None


@dataclass
class AnswerPipelineResult:
    input_path: Path
    template: TemplateConfig
    cases: list[CaseRecord]
    results: list[MatchResult]
    artifacts: AnswerArtifacts
    report: str
    summary: dict[str, int]


def answer_rfp(
    input_path: Path,
    template: TemplateConfig,
    output_dir: Path,
    *,
    config: Optional[AppConfig] = None,
    min_confidence: float = 0.0,
    use_llm: bool = False,
    model_key: str = DEFAULT_MODEL,
    on_event: Optional[PipelineEvent] = None,
) -> AnswerPipelineResult:
    """Run the complete parse, match, infer, and write pipeline."""
    config = config or AppConfig()
    config.ensure_dirs()

    input_path = Path(input_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    parsed: ParsedDocument | None = None
    try:
        parsed = parse_document(input_path, template, on_event=on_event)
        results = match_and_infer(
            parsed.cases,
            config=config,
            use_llm=use_llm,
            model_key=model_key,
            on_event=on_event,
        )

        if min_confidence > 0:
            apply_min_confidence(results, min_confidence)

        artifacts, report = write_outputs(
            input_path=input_path,
            output_dir=output_dir,
            template=template,
            parsed=parsed,
            results=results,
            on_event=on_event,
        )

        summary = summarize_results(results)
        _emit(on_event, "complete", summary=summary)
        return AnswerPipelineResult(
            input_path=input_path,
            template=template,
            cases=parsed.cases,
            results=results,
            artifacts=artifacts,
            report=report,
            summary=summary,
        )
    finally:
        if parsed is not None:
            parsed.parser.close()


def parse_document(
    input_path: Path,
    template: TemplateConfig,
    *,
    on_event: Optional[PipelineEvent] = None,
) -> ParsedDocument:
    _emit(on_event, "parse_start", input_path=str(input_path), file_name=input_path.name)
    t0 = time.time()
    parser = create_parser(input_path, template)
    parser.open()
    cases = parser.parse()
    elapsed = time.time() - t0
    parsed = ParsedDocument(
        parser=parser,
        cases=cases,
        header_row=parser_header_row(parser, template),
        column_map=parser_column_map(parser),
    )
    _emit(
        on_event,
        "parse_complete",
        total_cases=len(cases),
        elapsed=elapsed,
    )
    return parsed


def match_and_infer(
    cases: list[CaseRecord],
    *,
    config: AppConfig,
    use_llm: bool,
    model_key: str,
    on_event: Optional[PipelineEvent] = None,
) -> list[MatchResult]:
    _emit(on_event, "match_start", total_cases=len(cases))
    with KnowledgeStore(config.db_path) as store:
        vector_store = VectorStore(config.chroma_dir)
        vector_store.open()
        matcher = Matcher(store, vector_store)

        t0 = time.time()

        def _on_progress(done: int, total: int, exact_count: int):
            _emit(
                on_event,
                "match_progress",
                done=done,
                total=total,
                exact_count=exact_count,
                elapsed=time.time() - t0,
            )

        results = matcher.match_batch(cases, on_progress=_on_progress)
        _emit(
            on_event,
            "match_complete",
            summary=summarize_results(results),
            elapsed=time.time() - t0,
        )

        ref_count = apply_deep_search(results, store, vector_store, on_event=on_event)

        if use_llm:
            apply_llm_inference(
                results,
                matcher,
                model_key=model_key,
                on_event=on_event,
            )
        else:
            _emit(on_event, "llm_skipped", reason="disabled")

        _emit(
            on_event,
            "match_pipeline_complete",
            summary=summarize_results(results),
            ref_count=ref_count,
        )
        return results


def apply_deep_search(
    results: list[MatchResult],
    store: KnowledgeStore,
    vector_store: VectorStore,
    *,
    on_event: Optional[PipelineEvent] = None,
    threshold: float = 0.3,
) -> int:
    candidates = [
        (i, r)
        for i, r in enumerate(results)
        if r.match_level in (MatchLevel.NEW_CASE, MatchLevel.SEMANTIC_MID)
    ]
    if not candidates:
        _emit(on_event, "deep_search_skipped")
        return 0

    _emit(on_event, "deep_search_start", total_cases=len(candidates))
    t0 = time.time()
    query_texts = [r.source_case.requirement_text for _, r in candidates]
    all_hits = vector_store.search_batch(query_texts, n_results=5)

    ref_count = 0
    for (idx, result), hits in zip(candidates, all_hits):
        if not hits:
            continue
        best_id, best_score = hits[0]
        if best_score < threshold:
            continue
        matched = store.find_exact(normalize_case_id(best_id))
        if not matched:
            continue
        best_case = matched[0]
        results[idx] = MatchResult(
            source_case=result.source_case,
            matched_case=best_case,
            match_level=MatchLevel.SEMANTIC_REF,
            confidence=compute_confidence(MatchLevel.SEMANTIC_REF, best_score),
            similarity_score=best_score,
            notes=(
                f"Ref from KB (score={best_score:.3f}): "
                f"{best_case.case_id} | {best_case.response_status}"
            ),
        )
        ref_count += 1

    _emit(
        on_event,
        "deep_search_complete",
        ref_count=ref_count,
        total_cases=len(candidates),
        new_count=len(candidates) - ref_count,
        elapsed=time.time() - t0,
    )
    return ref_count


def apply_llm_inference(
    results: list[MatchResult],
    matcher: Matcher,
    *,
    model_key: str,
    on_event: Optional[PipelineEvent] = None,
    max_errors: int = 3,
) -> int:
    new_indices = [
        (i, r)
        for i, r in enumerate(results)
        if r.match_level == MatchLevel.NEW_CASE
    ]
    if not new_indices:
        _emit(on_event, "llm_skipped", reason="no_new_cases")
        return 0

    _emit(on_event, "llm_start", total_cases=len(new_indices), model_key=model_key)
    t0 = time.time()
    llm = create_llm(model_key)
    inferred = 0
    errors = 0
    for idx, result in new_indices:
        try:
            similar = [
                hit_case
                for hit_case, _ in matcher.deep_search(result.source_case, n_results=3)
            ]
            results[idx] = llm.infer(result.source_case, similar)
            inferred += 1
            _emit(
                on_event,
                "llm_progress",
                done=inferred,
                total=len(new_indices),
                case_id=result.source_case.case_id,
            )
        except Exception as exc:
            errors += 1
            _emit(
                on_event,
                "llm_error",
                case_id=result.source_case.case_id,
                error=str(exc),
                errors=errors,
            )
            if errors >= max_errors:
                _emit(on_event, "llm_aborted", errors=errors)
                break

    _emit(
        on_event,
        "llm_complete",
        inferred=inferred,
        errors=errors,
        elapsed=time.time() - t0,
    )
    return inferred


def apply_min_confidence(results: list[MatchResult], min_confidence: float):
    for result in results:
        if result.confidence < min_confidence:
            result.matched_case = None
            result.notes += f" (below min confidence {min_confidence})"


def write_outputs(
    *,
    input_path: Path,
    output_dir: Path,
    template: TemplateConfig,
    parsed: ParsedDocument,
    results: list[MatchResult],
    on_event: Optional[PipelineEvent] = None,
) -> tuple[AnswerArtifacts, str]:
    _emit(on_event, "write_start", output_dir=str(output_dir))
    t0 = time.time()

    answered_path = output_dir / f"answered_{input_path.name}"
    diff_path = output_dir / f"diff_{input_path.name}"
    report_path = output_dir / f"report_{input_path.stem}.txt"

    diff_result: Optional[Path] = None
    if template.is_word or input_path.suffix.lower() == ".docx":
        writer = WordWriter(
            source_path=input_path,
            output_path=answered_path,
            template=template,
        )
        writer.write(results)
    else:
        writer = ExcelWriter(
            source_path=input_path,
            output_path=answered_path,
            template=template,
            header_row=parsed.header_row,
            column_map=parsed.column_map,
        )
        writer.write(results)
        diff_result = writer.write_diff(results, diff_path)

    report = generate_report(results, input_path.name, report_path)
    artifacts = AnswerArtifacts(
        answered_path=answered_path,
        report_path=report_path,
        diff_path=diff_result,
    )
    _emit(
        on_event,
        "write_complete",
        answered_path=str(answered_path),
        report_path=str(report_path),
        diff_path=str(diff_result) if diff_result else None,
        elapsed=time.time() - t0,
    )
    return artifacts, report


def summarize_results(results: list[MatchResult]) -> dict[str, int]:
    counts = Counter(result.match_level for result in results)
    summary = {level.value: counts.get(level, 0) for level in MatchLevel}
    summary["total"] = len(results)
    summary["need_review"] = sum(1 for result in results if result.needs_review)
    summary["auto_filled"] = counts.get(MatchLevel.EXACT, 0)
    return summary


def _emit(on_event: Optional[PipelineEvent], event: str, **payload):
    if on_event:
        on_event(event, payload)
