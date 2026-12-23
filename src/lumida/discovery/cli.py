"""``lumida discover``, ``lumida relationships``, ``lumida docs`` commands."""

import argparse
import getpass
from pathlib import Path

from sqlalchemy.orm import Session

from lumida.discovery.catalog import load_catalog
from lumida.discovery.discover import discover
from lumida.discovery.docs import DEFAULT_DOCS_DIR, generate_docs
from lumida.discovery.map import column_history, database_map, to_mermaid
from lumida.discovery.store import current_relationships, find_relationship, review
from lumida.graph.models import (
    Asset,
    AssetColumn,
    Relationship,
    RelationshipKind,
    RelationshipStatus,
    utcnow,
)
from lumida.ingestion.cli import store_session
from lumida.ingestion.sources import get_source


def add_discovery_parsers(
    subcommands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    p = subcommands.add_parser(
        "discover", help="find relationships (incl. undeclared FKs) and check them"
    )
    p.add_argument("name", help="data source name")

    rel = subcommands.add_parser("relationships", help="list and review relationships")
    commands = rel.add_subparsers(dest="rel_command", required=True)
    p = commands.add_parser("list", help="current relationships of a source")
    p.add_argument("name")
    p.add_argument("--all", action="store_true", help="include rejected ones")
    p = commands.add_parser(
        "review", help="AI second opinion on unsure relationships (advice; you decide)"
    )
    p.add_argument("name")
    p.add_argument("--again", action="store_true", help="also re-review ones already reviewed")
    for verb in ("confirm", "reject"):
        p = commands.add_parser(verb, help=f"{verb} a relationship (by id prefix)")
        p.add_argument("id")
        p.add_argument("--by", default=None, help="reviewer name (default: OS user)")

    p = subcommands.add_parser("docs", help="generate a data dictionary + relationship map")
    p.add_argument("name")
    p.add_argument("--out", type=Path, default=DEFAULT_DOCS_DIR)

    p = subcommands.add_parser("map", help="the whole database's links as a Mermaid diagram")
    p.add_argument("name")
    p.add_argument("--out", type=Path, default=None, help="write to this file (default: print)")

    p = subcommands.add_parser(
        "question", help="ask about a database in plain English (from what Lumida knows)"
    )
    p.add_argument("name", help="data source name")
    p.add_argument("text", help='e.g. "what broke in orders this week?"')
    p.add_argument("--no-ai", action="store_true", help="search only, even if AI is on")

    p = subcommands.add_parser("column", help="a column's measurements over time")
    p.add_argument("name", help="data source name")
    p.add_argument("table", help="schema.table")
    p.add_argument("column")
    p.add_argument("--days", type=int, default=30)


def run_discover_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        result = discover(session, get_source(session, args.name))
        print(f"discovery of {args.name}: {result.summary()}")
        for c in result.proposed:
            print(
                f"  + {c.child.ref}({', '.join(c.child_columns)}) -> "
                f"{c.parent.ref}({', '.join(c.parent_columns)})  confidence {c.confidence:.2f}"
            )
    return 0


def run_relationships_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        if args.rel_command == "list":
            catalog = load_catalog(session, get_source(session, args.name))
            for rel in sorted(current_relationships(session, catalog), key=lambda r: str(r.id)):
                if rel.status is RelationshipStatus.REJECTED and not args.all:
                    continue
                conf = f"{rel.confidence:.2f}" if rel.confidence is not None else "  - "
                kind = "FK " if rel.kind is RelationshipKind.DECLARED else "inf"
                print(
                    f"{str(rel.id)[:8]}  {kind}  {rel.status.value:9}  {conf}  "
                    f"{_describe(session, rel)}{_ai_opinion(rel)}"
                )
        elif args.rel_command == "review":
            # Imported here: only this command needs an LLM.
            from lumida.config import get_settings
            from lumida.reasoning.llm import llm_from_settings
            from lumida.reasoning.review_relationships import review_relationships

            source = get_source(session, args.name)
            result = review_relationships(
                session, source, llm_from_settings(get_settings()), again=args.again
            )
            print(result.summary())
            catalog = load_catalog(session, source)
            reviewed = [r for r in current_relationships(session, catalog) if _ai_opinion(r)]
            for rel in sorted(reviewed, key=_review_order):
                print(f"  {str(rel.id)[:8]}  {_describe(session, rel)}{_ai_opinion(rel)}")
                print(f"            {rel.evidence['ai_review'].get('reason', '')}")
            if reviewed:
                print("decide: lumida relationships confirm|reject ID")
        else:
            rel = find_relationship(session, args.id)
            status = (
                RelationshipStatus.CONFIRMED
                if args.rel_command == "confirm"
                else RelationshipStatus.REJECTED
            )
            review(session, rel, status, args.by or getpass.getuser(), utcnow())
            print(f"{status.value}: {_describe(session, rel)}")
    return 0


def run_docs_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        paths = generate_docs(session, get_source(session, args.name), args.out)
    for path in paths:
        print(f"wrote {path}")
    return 0


def _ai_opinion(rel: Relationship) -> str:
    """``  [AI: likely 0.85]`` for undecided relationships with an AI review."""
    review = rel.evidence.get("ai_review")
    if not review or rel.status is not RelationshipStatus.PROPOSED:
        return ""
    return f"  [AI: {review['verdict']} {review['confidence']:.2f}]"


def _review_order(rel: Relationship) -> tuple[int, float]:
    """Clear opinions first (likely, then unlikely), most confident first."""
    review = rel.evidence["ai_review"]
    rank = {"likely": 0, "unlikely": 1, "unsure": 2}.get(review["verdict"], 3)
    return rank, -float(review["confidence"])


def _describe(session: Session, rel: Relationship) -> str:
    parts = []
    for pair in rel.columns:
        child = session.get_one(AssetColumn, pair.from_column_key)
        parent = session.get_one(AssetColumn, pair.to_column_key)
        parts.append((child, parent))
    child_asset = session.get_one(Asset, parts[0][0].asset_key)
    parent_asset = session.get_one(Asset, parts[0][1].asset_key)
    return (
        f"{child_asset.schema_name}.{child_asset.name}({', '.join(c.name for c, _ in parts)}) -> "
        f"{parent_asset.schema_name}.{parent_asset.name}({', '.join(p.name for _, p in parts)})"
    )


def run_map_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        found = database_map(session, get_source(session, args.name))
        text = to_mermaid(found)
    if args.out is None:
        print(text, end="")
    else:
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}: {len(found.nodes)} tables, {len(found.edges)} links")
    return 0


def _num(value: float | None, digits: int = 0) -> str:
    return "-" if value is None else f"{value:,.{digits}f}"


def run_column_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        src = get_source(session, args.name)
        points = column_history(session, src, args.table, args.column, days=args.days,
                                now=utcnow())  # fmt: skip
    if not points:
        print(f"no measurements of {args.table}.{args.column} in the last {args.days} days")
        return 0
    print(f"{args.table}.{args.column}, last {args.days} days")
    print(f"{'measured':17}  {'rows':>12}  {'null rate':>9}  {'distinct':>10}  {'mean':>12}")
    for p in points:
        rate = "-" if p.null_rate is None else f"{p.null_rate:.2%}"
        print(f"{p.at:%Y-%m-%d %H:%M}  {_num(p.row_count):>12}  {rate:>9}  "
              f"{_num(p.distinct_count):>10}  {_num(p.mean, 2):>12}")  # fmt: skip
    return 0


def run_question_command(args: argparse.Namespace) -> int:
    from lumida.config import get_settings
    from lumida.reasoning.answers import ask_llm, search
    from lumida.reasoning.llm import LLMNotConfiguredError, llm_from_settings

    with store_session() as session:
        src = get_source(session, args.name)
        llm = None
        if not args.no_ai:
            try:
                llm = llm_from_settings(get_settings())
            except LLMNotConfiguredError:
                llm = None
        answer = ask_llm(session, src, args.text, llm) if llm else search(session, src, args.text)
    print(answer.text)
    for c in answer.cites:
        ref = c.ref[:8] if c.kind == "problem" else c.ref
        print(f"  {c.kind:8} {ref:24} {c.label if c.label != c.ref else ''}")
    if answer.by != "search":
        print(f"(answered by {answer.by} from what Lumida knows; no data was sent)")
    return 0
