"""``lumida semantic ...``: draft a semantic layer from what Lumida knows, review it, and
export the approved part as a dbt project folder."""

import argparse
import getpass
import json
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from lumida.discovery.catalog import Catalog, load_catalog
from lumida.graph.models import DataSource, RuleStatus, SemanticElement, utcnow
from lumida.ingestion.cli import store_session
from lumida.ingestion.sources import get_source
from lumida.semantic_layer.export_dbt import PROJECT_FILE, export_dbt
from lumida.semantic_layer.store import (
    draft_and_save,
    elements_of,
    find_element,
    rename_element,
    review_element,
)

# asset key -> (table ref, {column key: column name})
Names = dict[uuid.UUID, tuple[str, dict[uuid.UUID, str]]]

_ACTIONS = {
    "approve": RuleStatus.ACTIVE,
    "reject": RuleStatus.REJECTED,
    "disable": RuleStatus.DISABLED,
    "enable": RuleStatus.ACTIVE,
    "reconsider": RuleStatus.PROPOSED,
}


def add_semantic_layer_parser(
    subcommands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    semantic = subcommands.add_parser(
        "semantic", help="draft a semantic layer (entities, dimensions, metrics) and export it"
    )
    commands = semantic.add_subparsers(dest="semantic_command", required=True)
    p = commands.add_parser("draft", help="draft (or refresh) it from what Lumida knows")
    p.add_argument("name", help="data source name")
    p = commands.add_parser("list", help="the elements with their status and id")
    p.add_argument("name")
    p.add_argument("--status", choices=[s.value for s in RuleStatus])
    p.add_argument("--table", help="only this table (schema.table)")
    p = commands.add_parser("show", help="one element: definition, why, review history")
    p.add_argument("name")
    p.add_argument("id", help="element id (or a unique prefix)")
    for action, status in _ACTIONS.items():
        p = commands.add_parser(action, help=f"make elements {status.value}")
        p.add_argument("name")
        p.add_argument("ids", nargs="*", metavar="id", help="element ids (or unique prefixes)")
        if action == "approve":
            p.add_argument(
                "--all-proposed",
                action="store_true",
                help="approve every proposed element (after reading the list)",
            )
        p.add_argument("--note", help="why (kept in the element's history)")
        p.add_argument("--by", help="reviewer name (default: OS user)")
    p = commands.add_parser("rename", help="give an element a better name")
    p.add_argument("name")
    p.add_argument("id")
    p.add_argument("new_name")
    p.add_argument("--by", help="who (default: OS user)")
    p = commands.add_parser("export", help="the approved elements as a dbt project folder")
    p.add_argument("name")
    p.add_argument(
        "--out",
        type=Path,
        required=True,
        help="folder: a dbt project (files go to models/lumida/) or a new one",
    )
    p.add_argument("--format", choices=["dbt"], default="dbt", help="only dbt for now")
    p.add_argument(
        "--include-proposed",
        action="store_true",
        help="also write elements not reviewed yet (a preview)",
    )
    p.add_argument(
        "--no-time-spine",
        action="store_true",
        help="your project already has a MetricFlow time spine",
    )


def run_semantic_layer_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        source = get_source(session, args.name)
        command = args.semantic_command
        if command == "draft":
            result = draft_and_save(session, source, load_catalog(session, source), now=utcnow())
            print(result.summary())
            for table, why in sorted(result.draft.skipped.items()):
                print(f"  skipped {table}: {why}")
            if result.created:
                print(
                    f"review: lumida semantic list {source.name} --status proposed, then "
                    f"lumida semantic approve|reject {source.name} ID ..."
                )
        elif command == "list":
            status = RuleStatus(args.status) if args.status else None
            catalog = load_catalog(session, source)
            names = _names(catalog)
            found = elements_of(session, source, status)
            if args.table:
                found = [e for e in found if names.get(e.asset_key, ("", {}))[0] == args.table]
            for e in found:
                print(_line(e, names))
            print(f"{len(found)} elements")
        elif command == "show":
            element = find_element(session, source, args.id)
            print(_describe(element, _names(load_catalog(session, source))))
        elif command == "rename":
            element = find_element(session, source, args.id)
            rename_element(
                session, element, args.new_name, actor=args.by or getpass.getuser(), now=utcnow()
            )
            print(f"{str(element.id)[:8]} is now called {element.name}")
        elif command == "export":
            return _export(session, source, args)
        else:
            return _review(session, source, args)
    return 0


def _review(session: Session, source: DataSource, args: argparse.Namespace) -> int:
    if getattr(args, "all_proposed", False):
        elements = elements_of(session, source, RuleStatus.PROPOSED)
    else:
        if not args.ids:
            raise LookupError("give one or more element ids (or --all-proposed to approve all)")
        # Look every id up first, so a typo changes nothing.
        elements = [find_element(session, source, i) for i in args.ids]
    for element in elements:
        review_element(
            session,
            element,
            _ACTIONS[args.semantic_command],
            actor=args.by or getpass.getuser(),
            now=utcnow(),
            note=args.note,
        )
        print(f"{str(element.id)[:8]} is now {element.status.value}: {element.name}")
    print(f"{len(elements)} elements changed")
    return 0


def _export(session: Session, source: DataSource, args: argparse.Namespace) -> int:
    out_dir: Path = args.out
    new_project = not (out_dir / PROJECT_FILE).exists()
    result = export_dbt(
        session,
        source,
        load_catalog(session, source),
        include_proposed=args.include_proposed,
        time_spine=not args.no_time_spine,
        new_project=new_project,
    )
    for path, text in sorted(result.files.items()):
        target = out_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for warning in result.warnings:
        print(f"  warning: {warning}")
    print(f"wrote {result.summary()} to {out_dir}")
    if not result.models:
        print("nothing approved yet: lumida semantic approve, or --include-proposed to preview")
    elif new_project:
        print(
            f"new dbt project: add a profile named lumida_semantic_layer, then dbt parse "
            f"in {out_dir}"
        )
    return 0


def _names(catalog: Catalog) -> Names:
    return {
        t.asset_key: (t.ref, {c.column_key: c.name for c in t.columns.values()})
        for t in catalog.tables.values()
    }


def _subject(e: SemanticElement, names: Names) -> str:
    table, columns = names.get(e.asset_key, ("(table gone)", {}))
    if e.column_key is None:
        return table
    return f"{table}.{columns.get(e.column_key, '(column gone)')}"


def _line(e: SemanticElement, names: Names) -> str:
    kind = f"{e.kind.value}/{e.definition.get('role', '')}"
    return f"{str(e.id)[:8]}  {e.status.value:8} {kind:22} {e.name:30} {_subject(e, names)}"


def _describe(e: SemanticElement, names: Names) -> str:
    lines = [
        f"{e.name}  ({e.kind.value} on {_subject(e, names)})",
        f"  id:      {e.id}",
        f"  status:  {e.status.value}   origin: {e.origin.value}   by: {e.created_by}",
        f"  why:     {e.evidence.get('why', '-')}",
        "  definition:",
    ]
    lines += [f"    {line}" for line in json.dumps(e.definition, indent=2).splitlines()]
    history = e.evidence.get("review_history", [])
    if history:
        lines += ["  history:"]
        for h in history:
            if "renamed" in h:
                lines.append(
                    f"    {h['at']}  {h['by']}: renamed {h['renamed'][0]} -> {h['renamed'][1]}"
                )
            else:
                note = f"  ({h['note']})" if h.get("note") else ""
                lines.append(f"    {h['at']}  {h['by']}: {h['from']} -> {h['to']}{note}")
    return "\n".join(lines)
