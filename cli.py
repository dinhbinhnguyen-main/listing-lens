"""Rich-powered CLI for fast multi-image Facebook screenshot analysis."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.table import Table

from core.config import DEFAULT_MIN_INTERVAL_SEC, get_api_key
from core.db import ListingDB
from core.extractor import GeminiExtractor, list_available_models
from core.pipeline import IngestItemResult, collect_image_paths, process_images

console = Console()
err_console = Console(stderr=True)


def _format_vnd(amount: Optional[int]) -> str:
    if amount is None:
        return "[dim]N/A[/dim]"
    return f"{amount:,} VND"


def _format_price_range(rec: dict) -> str:
    p_min = rec.get("price_vnd_month")
    p_max = rec.get("price_vnd_max")
    if p_min is None:
        return "[dim]N/A[/dim]"
    if p_max is not None and p_max != p_min:
        return f"{p_min:,} - {p_max:,} VND"
    return f"{p_min:,} VND"


def _style_status(status: Optional[str]) -> str:
    if status == "OK":
        return "[bold green]OK[/bold green]"
    if status == "NEEDS_REVIEW":
        return "[bold yellow]NEEDS_REVIEW[/bold yellow]"
    if status == "REVIEWED":
        return "[bold cyan]REVIEWED[/bold cyan]"
    return f"[dim]{status or 'UNKNOWN'}[/dim]"


def _build_results_table(title: str, rows: list[dict]) -> Table:
    table = Table(
        title=title,
        box=box.ROUNDED,
        show_lines=False,
        header_style="bold cyan",
        expand=True,
    )
    table.add_column("ID", style="dim", justify="right", width=4)
    table.add_column("Status", width=12)
    table.add_column("Type", width=11)
    table.add_column("Rent", justify="right", width=14)
    table.add_column("Phone", width=11)
    table.add_column("Address", ratio=2)
    table.add_column("Poster", ratio=1)

    for r in rows:
        table.add_row(
            str(r.get("id") or "—"),
            _style_status(r.get("status")),
            r.get("property_type") or "OTHER",
            _format_price_range(r),
            r.get("phone") or "[dim]N/A[/dim]",
            r.get("address_raw") or "[dim]N/A[/dim]",
            r.get("poster_name") or "[dim]Unknown[/dim]",
        )
    return table


def cmd_analyze(args: argparse.Namespace) -> int:
    with console.status("[bold cyan]Scanning paths for screenshots...[/bold cyan]"):
        image_paths = collect_image_paths(args.paths)

    if not image_paths:
        err_console.print(
            Panel(
                "No supported images found ([bold].jpg, .jpeg, .png, .webp[/bold]).",
                title="Input Error",
                border_style="red",
            )
        )
        return 1

    mode_label = "[yellow]DRY RUN (no DB writes)[/yellow]" if args.dry_run else "[green]LIVE INGEST (SQLite WAL)[/green]"
    console.print(
        Panel(
            f"Images queued: [bold]{len(image_paths)}[/bold]  |  Mode: {mode_label}  |  "
            f"Primary model: [bold cyan]{args.model or 'gemini-3.8-flash'}[/bold cyan]",
            title="Rental Screenshot Analyzer",
            border_style="cyan",
        )
    )

    try:
        db = ListingDB()
        extractor = GeminiExtractor(
            primary_model=args.model,
            min_interval_sec=args.interval,
            allow_paid_fallback=True if args.paid_fallback else None,
        )
    except Exception as exc:
        err_console.print(
            Panel(str(exc), title="Initialization Error", border_style="red")
        )
        return 1

    results: list[IngestItemResult] = []
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=32),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
    )

    with progress:
        task_id = progress.add_task("Processing screenshots...", total=len(image_paths))

        def on_progress(idx: int, total: int, item: IngestItemResult) -> None:
            name = item.source_path.name
            progress.update(
                task_id,
                completed=idx,
                description=f"[cyan]Processing[/cyan] {name}",
            )
            if item.status == "SKIPPED_DUPLICATE":
                progress.console.print(
                    f"  [dim][{idx}/{total}][/dim] [blue]SKIP[/blue] (duplicate SHA-256): {name}"
                )
            elif item.status == "ERROR":
                progress.console.print(
                    f"  [dim][{idx}/{total}][/dim] [bold red]ERROR[/bold red]: {name} -> {item.error}"
                )
            else:
                rec = item.record or {}
                progress.console.print(
                    f"  [dim][{idx}/{total}][/dim] [bold green]{item.status}[/bold green] "
                    f"([dim]{rec.get('model_used')}[/dim]) {name} · "
                    f"{_style_status(rec.get('status'))} · "
                    f"{_format_price_range(rec)} · {rec.get('phone') or '[dim]No phone[/dim]'}"
                )

        results = process_images(
            image_paths=image_paths,
            db=db,
            extractor=extractor,
            reprocess=args.reprocess,
            dry_run=args.dry_run,
            progress_callback=on_progress,
        )

    processed_records = [
        r.record for r in results if r.status in ("IMPORTED", "DRY_RUN") and r.record
    ]
    imported = len(processed_records)
    skipped = sum(1 for r in results if r.status == "SKIPPED_DUPLICATE")
    errors = sum(1 for r in results if r.status == "ERROR")
    needs_review = sum(1 for r in processed_records if r.get("status") == "NEEDS_REVIEW")

    if processed_records:
        console.print()
        console.print(_build_results_table("Extracted Listings", processed_records))

    summary_text = (
        f"[bold green]Processed:[/bold green] {imported}   "
        f"[bold blue]Skipped duplicates:[/bold blue] {skipped}   "
        f"[bold yellow]Needs review:[/bold yellow] {needs_review}   "
        f"[bold red]Errors:[/bold red] {errors}"
    )
    console.print(Panel(summary_text, title="Batch Summary", border_style="green" if errors == 0 else "yellow"))

    if args.json:
        payload = [
            {
                "source_path": str(r.source_path),
                "status": r.status,
                "error": r.error,
                "record": r.record,
            }
            for r in results
        ]
        console.print_json(json.dumps(payload, ensure_ascii=False))

    return 1 if errors > 0 and imported == 0 else 0


def cmd_models(_args: argparse.Namespace) -> int:
    if not get_api_key():
        err_console.print(
            Panel(
                "GEMINI_API_KEY is not set in .env or environment variables.",
                title="Configuration Error",
                border_style="red",
            )
        )
        return 1

    with console.status("[bold cyan]Fetching available Gemini models...[/bold cyan]"):
        models = list_available_models()

    table = Table(title="Available Gemini Models (generateContent)", box=box.ROUNDED, header_style="bold cyan")
    table.add_column("#", style="dim", width=4, justify="right")
    table.add_column("Model ID", style="green")
    for idx, model_id in enumerate(models, start=1):
        table.add_row(str(idx), model_id)
    console.print(table)
    return 0


def cmd_stats(_args: argparse.Namespace) -> int:
    db = ListingDB()
    stats = db.get_stats()

    table = Table(title="Database Statistics", box=box.ROUNDED, show_header=False)
    table.add_column("Metric", style="bold cyan")
    table.add_column("Value", justify="right")
    table.add_row("Total Listings", str(stats["total"]))
    table.add_row("Needs Review", f"[yellow]{stats['needs_review']}[/yellow]")
    table.add_row("With Phone Number", f"[green]{stats['with_phone']}[/green]")
    table.add_row("Average Monthly Rent", _format_vnd(stats["avg_price"]))
    console.print(table)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    db = ListingDB()
    min_vnd = int(args.min_price * 1_000_000) if args.min_price is not None else None
    max_vnd = int(args.max_price * 1_000_000) if args.max_price is not None else None
    rows = db.query_listings(
        keyword=args.keyword or "",
        status=args.status,
        min_price_vnd=min_vnd,
        max_price_vnd=max_vnd,
        include_missing_price=True,
        limit=args.limit,
    )
    if not rows:
        console.print(Panel("No listings matched your query.", title="Search Results", border_style="yellow"))
        return 0

    console.print(_build_results_table(f"Search Results ({len(rows)} matched)", rows))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Analyze Facebook real estate rental screenshots using Gemini Vision.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser(
        "analyze",
        help="Analyze one or more image files and/or directories.",
    )
    p_analyze.add_argument(
        "paths",
        nargs="+",
        help="Image file paths and/or directories to scan recursively.",
    )
    p_analyze.add_argument(
        "--model",
        default=None,
        help="Override primary Gemini model (default: gemini-3.8-flash).",
    )
    p_analyze.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_MIN_INTERVAL_SEC,
        help=f"Minimum seconds between API calls (default: {DEFAULT_MIN_INTERVAL_SEC}).",
    )
    p_analyze.add_argument(
        "--reprocess",
        action="store_true",
        help="Re-analyze images even if their SHA-256 hash already exists in SQLite.",
    )
    p_analyze.add_argument(
        "--dry-run",
        action="store_true",
        help="Extract and print results without copying images or writing to SQLite.",
    )
    p_analyze.add_argument(
        "--paid-fallback",
        action="store_true",
        help="Fallback to paid models/key only if ALL free-tier models fail.",
    )
    p_analyze.add_argument(
        "--json",
        action="store_true",
        help="Print full JSON output after processing.",
    )
    p_analyze.set_defaults(func=cmd_analyze)

    p_models = sub.add_parser("models", help="List available Gemini models for your API key.")
    p_models.set_defaults(func=cmd_models)

    p_stats = sub.add_parser("stats", help="Show SQLite database summary statistics.")
    p_stats.set_defaults(func=cmd_stats)

    p_search = sub.add_parser("search", help="Search stored listings from terminal.")
    p_search.add_argument("-k", "--keyword", default="", help="Keyword in address/poster/phone/specs.")
    p_search.add_argument("--status", default="ALL", choices=["ALL", "OK", "NEEDS_REVIEW", "REVIEWED"])
    p_search.add_argument("--min-price", type=float, default=None, help="Min rent in million VND.")
    p_search.add_argument("--max-price", type=float, default=None, help="Max rent in million VND.")
    p_search.add_argument("--limit", type=int, default=50, help="Max results to display.")
    p_search.set_defaults(func=cmd_search)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
