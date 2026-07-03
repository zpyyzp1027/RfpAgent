"""Generate human-readable review reports for match results."""

from collections import Counter
from pathlib import Path

from rfp_agent.models import MatchResult, MatchLevel


def generate_report(
    results: list[MatchResult],
    input_file: str,
    output_path: Path | None = None,
) -> str:
    """Generate a text review report."""
    level_counts = Counter(r.match_level for r in results)
    total = len(results)

    lines = [
        "=" * 60,
        "  RFP Auto-Response Report",
        "=" * 60,
        f"  Input: {input_file}",
        f"  Total cases: {total}",
        "",
        "  Match Summary:",
    ]

    summary_items = [
        (MatchLevel.EXACT, "Exact match", "AUTO"),
        (MatchLevel.FUZZY_ID, "Fuzzy ID match", "CONFIRM"),
        (MatchLevel.SEMANTIC_HIGH, "Semantic (high)", "REVIEW"),
        (MatchLevel.SEMANTIC_MID, "Semantic (mid)", "REVIEW"),
        (MatchLevel.SEMANTIC_REF, "Ref from KB (deep)", "REF"),
        (MatchLevel.LLM_INFERRED, "LLM inferred", "REVIEW"),
        (MatchLevel.NEW_CASE, "New case", "MANUAL"),
    ]

    for level, label, tag in summary_items:
        cnt = level_counts.get(level, 0)
        if cnt > 0:
            pct = cnt / total * 100 if total else 0
            lines.append(f"    {label:.<25} {cnt:>5} ({pct:5.1f}%)  [{tag}]")

    auto_count = level_counts.get(MatchLevel.EXACT, 0)
    auto_pct = auto_count / total * 100 if total else 0
    review_count = total - auto_count
    lines.extend([
        "",
        f"  Auto-filled: {auto_count} ({auto_pct:.1f}%)",
        f"  Need review: {review_count}",
        "-" * 60,
    ])

    new_cases = [r for r in results if r.match_level == MatchLevel.NEW_CASE]
    if new_cases:
        lines.extend([
            "",
            f"  NEW CASES ({len(new_cases)}):",
            "",
        ])
        for i, r in enumerate(new_cases, 1):
            desc = r.source_case.requirement_text[:80]
            lines.append(f"    {i}. [{r.source_case.case_id}] {desc}")
            if len(r.source_case.requirement_text) > 80:
                lines[-1] += "..."

    review_cases = [
        r for r in results
        if r.match_level in (
            MatchLevel.FUZZY_ID, MatchLevel.SEMANTIC_HIGH,
            MatchLevel.SEMANTIC_MID, MatchLevel.SEMANTIC_REF,
            MatchLevel.LLM_INFERRED,
        )
    ]
    if review_cases:
        lines.extend([
            "",
            f"  CASES NEEDING REVIEW ({len(review_cases)}):",
            "",
        ])
        for i, r in enumerate(review_cases[:20], 1):
            matched_id = r.matched_case.case_id if r.matched_case else "N/A"
            lines.append(
                f"    {i}. [{r.source_case.case_id}] -> [{matched_id}] "
                f"({r.match_level.value}, conf={r.confidence:.2f})"
            )
        if len(review_cases) > 20:
            lines.append(f"    ... and {len(review_cases) - 20} more")

    lines.extend(["", "=" * 60])
    report = "\n".join(lines)

    if output_path:
        output_path = Path(output_path)
        output_path.write_text(report, encoding="utf-8")

    return report
