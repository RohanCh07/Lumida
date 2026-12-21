"""``lumida migration check|report PAIR``: did every row arrive unchanged?"""

import argparse
import getpass
from pathlib import Path

from lumida.graph.models import DataSource
from lumida.ingestion.cli import store_session
from lumida.migration.check import MigrationSettings, latest_checks, run_migration_check
from lumida.migration.render import migration_to_html
from lumida.reconcile.run import get_pair


def add_migration_parser(
    subcommands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    mig = subcommands.add_parser(
        "migration", help="check that every row of a reconciliation pair arrived unchanged"
    )
    commands = mig.add_subparsers(dest="migration_command", required=True)
    p = commands.add_parser("check", help="compare every row, by key (reads keys only)")
    p.add_argument("pair", help="a reconciliation pair (lumida reconcile add)")
    p.add_argument("--ignore", action="append", default=[], metavar="COLUMN",
                   help="leave this column out, e.g. etl_loaded_at (repeatable)")  # fmt: skip
    p.add_argument("--no-trim", action="store_true", help="trailing spaces count as different")
    p = commands.add_parser("report", help="write the latest check as an HTML page")
    p.add_argument("pair")
    p.add_argument("--out", help="file to write (default: lumida-migration-PAIR.html)")


def run_migration_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        pair = get_pair(session, args.pair)
        left = session.get_one(DataSource, pair.left_source_id).name
        right = session.get_one(DataSource, pair.right_source_id).name
        if args.migration_command == "check":
            settings = MigrationSettings(ignore_columns=args.ignore, trim_strings=not args.no_trim)
            _, result = run_migration_check(session, pair, by=getpass.getuser(),
                                            settings=settings, progress=print)  # fmt: skip
            session.commit()
            print(result.summary())
            for t in result.tables:
                if not t.identical:
                    print(f"  {t.left}: {t.missing:,} missing, {t.extra:,} extra, "
                          f"{t.changed:,} changed{f' ({t.note})' if t.note else ''}")  # fmt: skip
            return 0 if result.safe else 1
        checks = latest_checks(session, pair, 1)
        if not checks:
            print(f"no migration check of {args.pair} yet: lumida migration check {args.pair}")
            return 1
        page = migration_to_html(checks[0], pair.name, left, right)
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in args.pair)
    out = Path(args.out or f"lumida-migration-{safe}.html")
    out.write_text(page, encoding="utf-8")
    print(f"wrote {out}")
    return 0
