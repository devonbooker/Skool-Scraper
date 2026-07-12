"""Command-line interface (Typer).

Commands::

    archive login     # interactive login; persists the session
    archive sync      # crawl new/updated content (incremental)
    archive search    # keyword / fuzzy search over archived lessons
    archive stats     # show archive counts and last-run summary
    archive export    # export to markdown / json / html
    archive verify    # confirm downloaded files still exist and match hashes
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path

import typer
from rich.table import Table

from .app import Application
from .config import load_settings
from .logger import console
from .search import fuzzy_search, keyword_search

app = typer.Typer(
    add_completion=False,
    help="Personal offline archiver for authorized Skool content.",
    no_args_is_help=True,
)


class ExportFormat(str, Enum):
    markdown = "markdown"
    json = "json"
    html = "html"


def _make_app(config: Path | None) -> Application:
    settings = load_settings(config) if config else None
    return Application(settings=settings)


# --------------------------------------------------------------------------- #
# Commands                                                                     #
# --------------------------------------------------------------------------- #


@app.command()
def login(
    config: Path | None = typer.Option(None, "--config", help="Path to config.yaml"),
    force: bool = typer.Option(False, "--force", help="Force re-login even if a session exists"),
) -> None:
    """Log in to Skool and persist the browser session for future runs."""
    application = _make_app(config)
    application.login(force=force)
    status = application.session_status()
    console.print(
        f"[green]Session ready[/green] "
        f"(cookies={status.get('cookies', 0)}, origins={status.get('origins', 0)})"
    )


@app.command()
def sync(
    config: Path | None = typer.Option(None, "--config", help="Path to config.yaml"),
    community: str | None = typer.Option(
        None, "--community", help="Restrict sync to a single community slug"
    ),
) -> None:
    """Crawl and archive new or updated content (incremental by default)."""
    application = _make_app(config)
    application.sync(only_community=community)


@app.command()
def search(
    query: str = typer.Argument(..., help="Search terms"),
    config: Path | None = typer.Option(None, "--config", help="Path to config.yaml"),
    community: str | None = typer.Option(None, "--community", help="Filter by community"),
    module: str | None = typer.Option(None, "--module", help="Filter by module title"),
    fuzzy: bool = typer.Option(False, "--fuzzy", help="Use typo-tolerant fuzzy search"),
    limit: int = typer.Option(25, "--limit", help="Maximum results"),
) -> None:
    """Search archived lessons by keyword (or fuzzy match)."""
    application = _make_app(config)
    with application.database.session() as session:
        if fuzzy:
            hits = fuzzy_search(session, query, community, module, limit)
        else:
            hits = keyword_search(session, query, community, module, limit)

    if not hits:
        console.print("[yellow]No matching lessons found.[/yellow]")
        raise typer.Exit(code=0)

    table = Table(title=f"Results for '{query}'")
    table.add_column("Score", justify="right")
    table.add_column("Lesson")
    table.add_column("Community")
    table.add_column("Module")
    for hit in hits:
        table.add_row(
            f"{hit.score:.0f}",
            hit.title,
            hit.community,
            hit.module,
        )
    console.print(table)
    for hit in hits[:5]:
        if hit.snippet:
            console.print(f"[dim]{hit.title}: {hit.snippet}[/dim]")


@app.command()
def stats(
    config: Path | None = typer.Option(None, "--config", help="Path to config.yaml"),
) -> None:
    """Show counts of archived entities and the last sync summary."""
    application = _make_app(config)
    data = application.stats()

    table = Table(title="Archive statistics", show_header=False)
    table.add_row("Communities", str(data["communities"]))
    table.add_row("Classrooms", str(data["classrooms"]))
    table.add_row("Modules", str(data["modules"]))
    table.add_row("Lessons", str(data["lessons"]))
    table.add_row("Media items", str(data["media"]))
    table.add_row(
        "Attachments",
        f"{data['attachments_downloaded']}/{data['attachments']} downloaded",
    )
    table.add_row("Last sync", data["last_sync"] or "never")
    if data["last_sync"]:
        table.add_row(
            "Last sync result",
            f"+{data['last_sync_new']} new, ~{data['last_sync_updated']} updated, "
            f"{data['last_sync_errors']} errors",
        )
    console.print(table)


@app.command()
def export(
    fmt: ExportFormat = typer.Argument(ExportFormat.markdown, help="Export format"),
    config: Path | None = typer.Option(None, "--config", help="Path to config.yaml"),
    out: Path = typer.Option(Path("data/export"), "--out", help="Output directory"),
) -> None:
    """Export the archive to markdown, json or html."""
    from .export import EXPORTERS

    application = _make_app(config)
    with application.database.session() as session:
        result = EXPORTERS[fmt.value](session, out)
    console.print(f"[green]Exported {fmt.value} to[/green] {result}")


@app.command()
def verify(
    config: Path | None = typer.Option(None, "--config", help="Path to config.yaml"),
) -> None:
    """Verify downloaded attachments still exist and match recorded hashes."""
    application = _make_app(config)
    report = application.verify()

    table = Table(title="Verification report", show_header=False)
    table.add_row("Checked", str(report.checked))
    table.add_row("[green]OK", str(report.ok))
    table.add_row("[red]Missing", str(report.missing))
    table.add_row("[red]Corrupt", str(report.corrupt))
    console.print(table)
    for problem in report.problems[:25]:
        console.print(f"[red]- {problem}[/red]")
    if report.missing or report.corrupt:
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
