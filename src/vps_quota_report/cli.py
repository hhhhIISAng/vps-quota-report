"""Command line interface for vps-quota-report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .core import (
    NodeReport,
    QuotaReportError,
    build_reports,
    fetch_panel,
    human_bytes,
    summarise,
)

STATUS_MARK = {
    "ok": "OK",
    "warning": "WARN",
    "critical": "CRITICAL",
    "offline": "OFFLINE",
    "unknown": "?",
}


def _load_json(path: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise QuotaReportError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise QuotaReportError(f"{path} is not valid JSON: {exc}") from exc


def _price(report: NodeReport) -> str:
    if report.price is None:
        return "-"
    return f"{report.currency}{report.price:g}"


def _expiry(report: NodeReport) -> str:
    if not report.expired_at:
        return "-"
    day = report.expired_at[:10]
    if report.days_to_expiry is None:
        return day
    return f"{day} ({report.days_to_expiry}d)"


def _percent(report: NodeReport) -> str:
    if report.used_percent is None:
        return "-"
    return f"{report.used_percent:.1f}%"


def render_table(reports: list[NodeReport]) -> str:
    header = (
        "STATUS", "NODE", "USED", "LIMIT", "LEFT", "USE%", "TYPE",
        "PRICE", "EXPIRES",
    )
    rows = []
    for r in reports:
        rows.append((
            STATUS_MARK.get(r.status, r.status),
            r.name,
            human_bytes(r.used_bytes),
            human_bytes(r.traffic_limit_bytes) if r.traffic_limit_bytes else "unset",
            human_bytes(r.remaining_bytes),
            _percent(r),
            r.traffic_limit_type,
            _price(r),
            _expiry(r),
        ))
    widths = [
        max(len(str(row[i])) for row in [header, *rows]) for i in range(len(header))
    ]

    def line(row: tuple[str, ...]) -> str:
        return "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row))

    out = [line(header), line(tuple("-" * w for w in widths))]
    out.extend(line(row) for row in rows)
    for r in reports:
        for mismatch in r.mismatches:
            out.append(f"  ! {r.name}: {mismatch}")
    summary = summarise(reports)
    out.append(
        f"\n{summary['nodes']} nodes, {summary['online']} online, "
        f"{summary['offline']} offline, {summary['mismatches']} mismatches; "
        f"total used {human_bytes(summary['total_used_bytes'])} of "
        f"{human_bytes(summary['total_limit_bytes'])} configured limits"
    )
    return "\n".join(out)


def render_markdown(reports: list[NodeReport]) -> str:
    def cell(text: str) -> str:
        return text.replace("|", "\\|")

    lines = [
        "| Status | Node | Used | Limit | Left | Use% | Type | Price | Expires |",
        "|---|---|---:|---:|---:|---:|---|---|---|",
    ]
    for r in reports:
        lines.append(
            "| {status} | {name} | {used} | {limit} | {left} | {pct} | "
            "{kind} | {price} | {expiry} |".format(
                status=STATUS_MARK.get(r.status, r.status),
                name=cell(r.name),
                used=human_bytes(r.used_bytes),
                limit=(
                    human_bytes(r.traffic_limit_bytes)
                    if r.traffic_limit_bytes else "unset"
                ),
                left=human_bytes(r.remaining_bytes),
                pct=_percent(r),
                kind=r.traffic_limit_type,
                price=_price(r),
                expiry=_expiry(r),
            )
        )
    for r in reports:
        for mismatch in r.mismatches:
            lines.append(f"\n- ⚠️ {cell(r.name)}: {cell(mismatch)}")
    return "\n".join(lines)


def render_json(reports: list[NodeReport]) -> str:
    return json.dumps(
        {
            "summary": summarise(reports),
            "nodes": [r.to_dict() for r in reports],
        },
        ensure_ascii=False,
        indent=2,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vps-quota-report",
        description=(
            "Traffic quota and expiry report for a Komari-monitored VPS "
            "fleet. Reads the panel's public API; no login needed unless "
            "the panel runs in private site mode."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    source = parser.add_argument_group("data source (choose one)")
    source.add_argument(
        "--panel",
        metavar="URL",
        help="Komari panel base URL, e.g. https://monitor.example.com",
    )
    source.add_argument(
        "--nodes-file",
        metavar="PATH",
        help="saved /api/nodes JSON response (offline use / testing)",
    )
    source.add_argument(
        "--status-file",
        metavar="PATH",
        help="saved common:getNodesLatestStatus JSON response",
    )
    parser.add_argument(
        "--expected",
        metavar="PATH",
        help=(
            "JSON file with the limit/type/expiry/price each node should "
            "have; differences from the panel are reported as mismatches"
        ),
    )
    parser.add_argument(
        "--format", choices=("table", "markdown", "json"), default="table"
    )
    parser.add_argument("--warn-percent", type=float, default=80.0)
    parser.add_argument("--critical-percent", type=float, default=95.0)
    parser.add_argument("--expiry-warn-days", type=int, default=7)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument(
        "--fail-on",
        choices=("never", "warning", "critical", "mismatch"),
        default="never",
        help="exit with code 2 when this condition is present (for cron/CI)",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.panel:
            nodes_payload, status_payload = fetch_panel(
                args.panel, timeout=args.timeout
            )
        elif args.nodes_file:
            nodes_payload = _load_json(args.nodes_file)
            status_payload = (
                _load_json(args.status_file) if args.status_file else None
            )
        else:
            build_parser().print_usage(sys.stderr)
            print(
                "error: give --panel URL or --nodes-file PATH",
                file=sys.stderr,
            )
            return 1
        expected = _load_json(args.expected) if args.expected else None
        reports = build_reports(
            nodes_payload,
            status_payload,
            expected,
            warn_percent=args.warn_percent,
            critical_percent=args.critical_percent,
            expiry_warn_days=args.expiry_warn_days,
        )
    except QuotaReportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    renderer = {
        "table": render_table,
        "markdown": render_markdown,
        "json": render_json,
    }[args.format]
    print(renderer(reports))

    if args.fail_on == "mismatch" and any(r.mismatches for r in reports):
        return 2
    if args.fail_on == "critical" and any(
        r.status in ("critical", "offline") for r in reports
    ):
        return 2
    if args.fail_on == "warning" and any(
        r.status in ("warning", "critical", "offline") for r in reports
    ):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
