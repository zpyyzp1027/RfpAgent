"""CLI entry point for the RFP Auto-Response Agent."""

from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from rfp_agent.config import AppConfig
from rfp_agent.models import MatchLevel, MatchResult
from rfp_agent.parser.template_loader import load_template, list_templates
from rfp_agent.parser.excel_parser import ExcelParser
from rfp_agent.parser.normalizer import normalize_case_id, extract_base_id
from rfp_agent.kb.store import KnowledgeStore
from rfp_agent.kb.vector_store import VectorStore
from rfp_agent.kb.importer import Importer
from rfp_agent.engine.matcher import Matcher
from rfp_agent.output.excel_writer import ExcelWriter
from rfp_agent.output.report import generate_report

console = Console()


@click.group()
@click.version_option(package_name="rfp-agent")
def main():
    """RFP Auto-Response Agent - Automate telecom operator bid responses."""
    pass


# ── import ──────────────────────────────────────────────

@main.command("import")
@click.option("--file", "file_path", type=click.Path(exists=True), help="Excel file to import")
@click.option("--dir", "dir_path", type=click.Path(exists=True), help="Directory of Excel files")
@click.option("--template", "-t", help="Template name (e.g., verizon, gcf)")
@click.option("--recursive", "-r", is_flag=True, help="Scan directory recursively")
@click.option("--replace", is_flag=True, help="Replace existing data from same source")
def import_cmd(file_path, dir_path, template, recursive, replace):
    """Import historical RFP documents into the knowledge base."""
    if not file_path and not dir_path:
        raise click.UsageError("Provide --file or --dir")

    config = AppConfig()
    config.ensure_dirs()

    with KnowledgeStore(config.db_path) as store:
        vs = VectorStore(config.chroma_dir)
        vs.open()
        importer = Importer(store, vector_store=vs)

        if file_path:
            if not template:
                raise click.UsageError("--template is required when using --file")
            tpl = load_template(template)
            result = importer.import_excel(Path(file_path), tpl, replace=replace)
            _print_import_result(result)
        else:
            results = importer.import_directory(
                Path(dir_path), template, recursive, replace
            )
            for r in results:
                _print_import_result(r)
            console.print(f"\n[bold]Total files processed: {len(results)}[/bold]")


def _print_import_result(result: dict):
    status = result.get("status", "unknown")
    file_name = result.get("file", "?")

    if status == "success":
        console.print(
            f"  [green]OK[/green] {file_name}: "
            f"{result['imported']} cases imported "
            f"({result.get('skipped_no_response', 0)} skipped, no response)"
        )
    elif status == "skipped":
        console.print(f"  [yellow]SKIP[/yellow] {file_name}: {result.get('reason', '')}")
    elif status == "warning":
        console.print(f"  [yellow]WARN[/yellow] {file_name}: {result.get('reason', '')}")
    else:
        console.print(f"  [red]ERR[/red] {file_name}: {result}")


# ── answer ──────────────────────────────────────────────

@main.command()
@click.option("--input", "input_path", required=True, type=click.Path(exists=True), help="RFP file to answer")
@click.option("--template", "-t", required=True, help="Template name")
@click.option("--output", "-o", "output_dir", type=click.Path(), default="./output", help="Output directory")
@click.option("--min-confidence", type=float, default=0.0, help="Minimum confidence to auto-fill")
@click.option("--use-llm", is_flag=True, help="Use LLM to infer responses for new cases")
def answer(input_path, template, output_dir, min_confidence, use_llm):
    """Auto-answer an RFP document using the knowledge base."""
    config = AppConfig()
    config.ensure_dirs()

    input_path = Path(input_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    tpl = load_template(template)

    console.print(f"\n[bold]Answering:[/bold] {input_path.name}")
    console.print(f"[bold]Template:[/bold] {tpl.operator} ({tpl.region})")

    parser = ExcelParser(input_path, tpl)
    parser.open()
    cases = parser.parse()
    console.print(f"[bold]Cases found:[/bold] {len(cases)}")

    with KnowledgeStore(config.db_path) as store:
        vs = VectorStore(config.chroma_dir)
        vs.open()
        matcher = Matcher(store, vector_store=vs)
        results = matcher.match_batch(cases)

        # Deep search: batch semantic search for NEW_CASE and SEMANTIC_MID
        diff_cases = [
            (i, r) for i, r in enumerate(results)
            if r.match_level in (MatchLevel.NEW_CASE, MatchLevel.SEMANTIC_MID)
        ]
        if diff_cases:
            console.print(
                f"[bold]Deep searching {len(diff_cases)} unmatched cases in KB...[/bold]"
            )
            query_texts = [r.source_case.requirement_text for _, r in diff_cases]
            all_hits = vs.search_batch(query_texts, n_results=5)

            ref_count = 0
            for (idx, r), hits in zip(diff_cases, all_hits):
                if not hits:
                    continue
                best_id, best_score = hits[0]
                if best_score >= 0.3:
                    from rfp_agent.engine.confidence import compute_confidence
                    matched = store.find_exact(normalize_case_id(best_id))
                    if not matched:
                        continue
                    best_case = matched[0]
                    results[idx] = MatchResult(
                        source_case=r.source_case,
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
            console.print(
                f"[bold]  -> {ref_count} cases matched via deep search, "
                f"{len(diff_cases) - ref_count} truly new[/bold]"
            )

    if use_llm:
        from rfp_agent.engine.llm_engine import create_llm
        new_cases = [r for r in results if r.match_level == MatchLevel.NEW_CASE]
        if new_cases:
            console.print(f"[bold]Running LLM inference on {len(new_cases)} new cases...[/bold]")
            llm = create_llm()
            for r in new_cases:
                similar = []
                if vs.count() > 0:
                    hits = vs.search(r.source_case.requirement_text, n_results=3)
                    for hit_id, _ in hits:
                        matched = store.find_exact(hit_id)
                        similar.extend(matched)
                llm_result = llm.infer(r.source_case, similar)
                idx = results.index(r)
                results[idx] = llm_result

    if min_confidence > 0:
        for r in results:
            if r.confidence < min_confidence:
                r.matched_case = None
                r.notes += f" (below min confidence {min_confidence})"

    output_file = output_dir / f"answered_{input_path.name}"
    writer = ExcelWriter(
        source_path=input_path,
        output_path=output_file,
        template=tpl,
        header_row=parser.header_row,
        column_map=parser.column_map,
    )
    writer.write(results)

    diff_file = output_dir / f"diff_{input_path.name}"
    diff_result = writer.write_diff(results, diff_file)

    parser.close()

    report = generate_report(results, input_path.name)
    console.print(report)

    report_file = output_dir / f"report_{input_path.stem}.txt"
    generate_report(results, input_path.name, report_file)

    console.print(f"\n[bold green]Output:[/bold green] {output_file}")
    console.print(f"[bold green]Report:[/bold green] {report_file}")
    if diff_result:
        console.print(f"[bold green]Diff:  [/bold green] {diff_result}")


# ── kb ──────────────────────────────────────────────────

@main.group()
def kb():
    """Knowledge base management commands."""
    pass


@kb.command()
def stats():
    """Show knowledge base statistics."""
    config = AppConfig()
    with KnowledgeStore(config.db_path) as store:
        s = store.stats()

    console.print(f"\n[bold]Knowledge Base Statistics[/bold]")
    console.print(f"  Total cases: {s['total_cases']}")

    if s["by_operator"]:
        table = Table(title="By Operator")
        table.add_column("Operator", style="cyan")
        table.add_column("Cases", justify="right")
        for op, cnt in s["by_operator"].items():
            table.add_row(op, str(cnt))
        console.print(table)

    if s["by_region"]:
        table = Table(title="By Region")
        table.add_column("Region", style="green")
        table.add_column("Cases", justify="right")
        for reg, cnt in s["by_region"].items():
            table.add_row(reg, str(cnt))
        console.print(table)

    if s["by_source"]:
        table = Table(title="By Source File")
        table.add_column("File", style="blue")
        table.add_column("Cases", justify="right")
        for src, cnt in s["by_source"].items():
            table.add_row(src, str(cnt))
        console.print(table)


# ── templates ───────────────────────────────────────────

@main.command("templates")
def list_templates_cmd():
    """List available operator templates."""
    templates = list_templates()
    console.print("\n[bold]Available templates:[/bold]")
    for name in templates:
        tpl = load_template(name)
        console.print(f"  [cyan]{name:12s}[/cyan]  {tpl.operator} ({tpl.region}) [{tpl.format}]")


# ── explain ─────────────────────────────────────────────

@main.command()
@click.option("--case-id", required=True, help="Case ID to look up")
def explain(case_id):
    """Look up a case ID in the knowledge base and show matching details."""
    config = AppConfig()
    normalized = normalize_case_id(case_id)
    base = extract_base_id(case_id)

    with KnowledgeStore(config.db_path) as store:
        exact = store.find_exact(normalized)
        fuzzy = store.find_by_base_id(base)

    console.print(f"\n[bold]Case ID:[/bold] {case_id}")
    console.print(f"[bold]Normalized:[/bold] {normalized}")
    console.print(f"[bold]Base ID:[/bold] {base}")

    if exact:
        console.print(f"\n[green]Exact matches ({len(exact)}):[/green]")
        for r in exact:
            console.print(f"  [{r.operator}] {r.response_status} | {r.source_file}")
            if r.response_detail:
                detail = r.response_detail[:120]
                console.print(f"    {detail}{'...' if len(r.response_detail) > 120 else ''}")
    else:
        console.print("\n[yellow]No exact matches[/yellow]")

    fuzzy_only = [r for r in fuzzy if normalize_case_id(r.case_id) != normalized]
    if fuzzy_only:
        console.print(f"\n[yellow]Fuzzy ID matches ({len(fuzzy_only)}):[/yellow]")
        for r in fuzzy_only:
            console.print(f"  [{r.operator}] {r.case_id} | {r.response_status} | {r.source_file}")


# ── web ────────────────────────────────────────────────

@main.command()
@click.option("--host", default="0.0.0.0", help="Host to bind")
@click.option("--port", "-p", default=8080, type=int, help="Port to listen on")
@click.option("--reload", is_flag=True, help="Auto-reload on code changes (dev mode)")
def web(host, port, reload):
    """Start the Web UI server."""
    import uvicorn
    from rfp_agent.config import PROJECT_ROOT
    log_file = PROJECT_ROOT / "data" / "logs" / "web.log"
    console.print(f"\n[bold green]Starting RFP Agent Web UI[/bold green]")
    console.print(f"  http://{host}:{port}")
    console.print(f"  Log file: {log_file}")
    console.print(f"  Press Ctrl+C to stop\n")
    uvicorn.run(
        "rfp_agent.web.app:app",
        host=host,
        port=port,
        reload=reload,
    )


if __name__ == "__main__":
    main()
