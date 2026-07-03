"""CLI entry point for the RFP Auto-Response Agent."""

from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from rfp_agent.config import AppConfig
from rfp_agent.parser.template_loader import load_template, list_templates
from rfp_agent.parser.normalizer import normalize_case_id, extract_base_id
from rfp_agent.kb.store import KnowledgeStore
from rfp_agent.kb.vector_store import VectorStore
from rfp_agent.kb.importer import Importer
from rfp_agent.services.answering import answer_rfp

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

    input_path = Path(input_path)
    output_dir = Path(output_dir)
    tpl = load_template(template)

    console.print(f"\n[bold]Answering:[/bold] {input_path.name}")
    console.print(f"[bold]Template:[/bold] {tpl.operator} ({tpl.region})")

    result = answer_rfp(
        input_path=input_path,
        template=tpl,
        output_dir=output_dir,
        config=config,
        min_confidence=min_confidence,
        use_llm=use_llm,
        on_event=_print_answer_event,
    )

    console.print(result.report)

    console.print(f"\n[bold green]Output:[/bold green] {result.artifacts.answered_path}")
    console.print(f"[bold green]Report:[/bold green] {result.artifacts.report_path}")
    if result.artifacts.diff_path:
        console.print(f"[bold green]Diff:  [/bold green] {result.artifacts.diff_path}")


def _print_answer_event(event: str, payload: dict):
    if event == "parse_complete":
        console.print(f"[bold]Cases found:[/bold] {payload['total_cases']}")
    elif event == "match_start":
        console.print("[bold]Matching knowledge base...[/bold]")
    elif event == "match_progress":
        done = payload["done"]
        total = payload["total"]
        if done == total or done % 500 == 0:
            console.print(
                f"  matched {done}/{total} "
                f"(exact/fuzzy {payload['exact_count']})"
            )
    elif event == "deep_search_start":
        console.print(
            f"[bold]Deep searching {payload['total_cases']} unmatched cases in KB...[/bold]"
        )
    elif event == "deep_search_complete":
        console.print(
            f"[bold]  -> {payload['ref_count']} cases matched via deep search, "
            f"{payload['new_count']} truly new[/bold]"
        )
    elif event == "llm_start":
        console.print(
            f"[bold]Running LLM inference on {payload['total_cases']} new cases...[/bold]"
        )
    elif event == "llm_error":
        console.print(
            f"[yellow]LLM failed for {payload['case_id']}: {payload['error']}[/yellow]"
        )
    elif event == "write_start":
        console.print("[bold]Writing output files...[/bold]")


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
