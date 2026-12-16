"""``lumida audit NAME``: write the Database Health Audit report to a file."""

import argparse
from pathlib import Path

from lumida.audit.render import to_html, to_markdown
from lumida.audit.report import build_audit
from lumida.graph.models import utcnow
from lumida.ingestion.cli import store_session
from lumida.ingestion.sources import get_source


def add_audit_parser(subcommands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = subcommands.add_parser(
        "audit", help="write a Database Health Audit report (HTML or Markdown) to share"
    )
    p.add_argument("name", help="data source name")
    p.add_argument("--out", help="file to write (default: lumida-audit-NAME-DATE.html/.md)")
    p.add_argument("--format", choices=["html", "md"], default="html")
    p.add_argument("--run", action="store_true",
                   help="run the whole nightly job first (no alerts sent)")  # fmt: skip


def audit_filename(name: str, fmt: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in name)
    return f"lumida-audit-{safe}-{utcnow():%Y-%m-%d}.{fmt}"


def run_audit_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        source = get_source(session, args.name)
        if args.run:
            from lumida.pipeline import run_pipeline

            result = run_pipeline(session, source, alert=False)
            print(result.summary())
        report = build_audit(session, source, utcnow())
        text = to_html(report) if args.format == "html" else to_markdown(report)
    out = Path(args.out or audit_filename(args.name, args.format))
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({report.problems_total} open problems, health "
          f"{'-' if report.health is None else f'{report.health:.0f}'})")  # fmt: skip
    if args.format == "html":
        print("  open it in a browser; Print > Save as PDF makes a PDF")
    return 0
