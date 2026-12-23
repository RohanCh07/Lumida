"""``lumida incidents``, ``lumida incident ...``, ``lumida changes`` and ``lumida change add``."""

import argparse
import getpass
from datetime import datetime

from sqlalchemy.orm import Session

from lumida.changes.settings import RECORDED_KINDS
from lumida.changes.store import record_change
from lumida.changes.timeline import ChangeList, changes_for, recent_changes
from lumida.graph.models import Asset, DataSource, Incident, utcnow
from lumida.incidents.grouping import incident_findings
from lumida.incidents.store import (
    assign,
    get_incident,
    incidents_of,
    rename,
    reopen,
    resolve,
)
from lumida.ingestion.cli import store_session
from lumida.ingestion.sources import default_tenant, get_source


def add_incident_parsers(
    subcommands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    p = subcommands.add_parser("incidents", help="related problems grouped into incidents")
    p.add_argument("name", nargs="?", help="data source name (default: every database)")
    p.add_argument("--status", choices=["open", "resolved", "all"], default="open")

    incident = subcommands.add_parser("incident", help="show or work on one incident")
    commands = incident.add_subparsers(dest="incident_command", required=True)
    p = commands.add_parser("show", help="its problems, history and what changed just before")
    p.add_argument("number", type=int)
    p = commands.add_parser("assign", help="give it an owner (an email; --none to clear)")
    p.add_argument("number", type=int)
    p.add_argument("owner", nargs="?")
    p.add_argument("--none", action="store_true", help="nobody owns it")
    p.add_argument("--by", help="who is doing this (default: OS user)")
    p = commands.add_parser("rename", help="give it a clearer title")
    p.add_argument("number", type=int)
    p.add_argument("title")
    p.add_argument("--by")
    for action, words in (("resolve", "resolve it and its problems"),
                          ("reopen", "reopen it and the problems resolved with it")):  # fmt: skip
        p = commands.add_parser(action, help=words)
        p.add_argument("number", type=int)
        p.add_argument("--note", help="why (kept in its history)")
        p.add_argument("--by")
    p = commands.add_parser("ticket", help="open a GitHub or Jira issue for it (LUMIDA_TICKETS)")
    p.add_argument("number", type=int)
    p.add_argument("--by")

    p = subcommands.add_parser("changes", help="what changed in a database recently")
    p.add_argument("name", help="data source name")
    p.add_argument("--days", type=float, default=7.0, help="how far back (default 7)")
    change = subcommands.add_parser("change", help="record a deploy, ETL change or migration")
    commands = change.add_subparsers(dest="change_command", required=True)
    p = commands.add_parser("add", help="record a change Lumida can't see by itself")
    p.add_argument("name", help="data source name")
    p.add_argument("title", help="what happened, e.g. 'deployed billing 2.3'")
    p.add_argument("--kind", choices=RECORDED_KINDS, default="deploy")
    p.add_argument("--at", help="when (ISO time with zone; default now)")
    p.add_argument("--by")


def _by(args: argparse.Namespace) -> str:
    return getattr(args, "by", None) or f"cli:{getpass.getuser()}"


def run_incidents_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        source = get_source(session, args.name) if args.name else None
        tenant = source.tenant_id if source else default_tenant(session).id
        found = incidents_of(session, source, tenant, args.status)
        for i in found:
            owner = i.owner or "no owner"
            ticket = f"  {i.ticket_key}" if i.ticket_key else ""
            count = len(incident_findings(session, i))
            print(f"{i.number:>5}  {i.severity.value:8} {i.status.value:8} {count:>3} problems  "
                  f"{owner:24} {i.title}{ticket}")  # fmt: skip
        print(f"{len(found)} incidents ({args.status})  (details: lumida incident show NUMBER)")
    return 0


def run_incident_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        incident = get_incident(session, args.number)
        now, command = utcnow(), args.incident_command
        if command == "show":
            print(describe_incident(session, incident))
        elif command == "assign":
            owner = None if args.none else args.owner
            if owner is None and not args.none:
                raise LookupError("give an email, or --none to clear the owner")
            assign(session, incident, owner, by=_by(args), now=now)
            print(f"incident {incident.number}: owner {incident.owner or 'nobody'}")
        elif command == "rename":
            rename(session, incident, args.title, by=_by(args), now=now)
            print(f"incident {incident.number}: {incident.title}")
        elif command == "resolve":
            n = resolve(session, incident, by=_by(args), now=now, note=args.note)
            print(f"incident {incident.number} resolved, with {n} problems")
        elif command == "reopen":
            n = reopen(session, incident, by=_by(args), now=now, note=args.note)
            print(f"incident {incident.number} reopened, with {n} problems")
        elif command == "ticket":
            from lumida.config import get_settings
            from lumida.incidents.tickets import open_ticket

            url = open_ticket(session, incident, get_settings(), by=_by(args), now=now)
            print(f"incident {incident.number}: ticket {incident.ticket_key} {url}")
    return 0


def run_changes_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        source = get_source(session, args.name)
        found = recent_changes(session, source, utcnow(), args.days)
        print(f"changes in {source.name} over the last {args.days:g} days:")
        print("\n".join(format_changes(found)) or "  none recorded or measured")
    return 0


def run_change_command(args: argparse.Namespace) -> int:
    with store_session() as session:
        source = get_source(session, args.name)
        at = datetime.fromisoformat(args.at) if args.at else None
        event = record_change(session, source, title=args.title, kind=args.kind, at=at,
                              by=_by(args))  # fmt: skip
        print(f"recorded {event.kind} at {event.at.isoformat()}: {event.title}")
    return 0


def format_changes(found: ChangeList | None) -> list[str]:
    if found is None:
        return []
    lines = [
        f"  {c.at:%Y-%m-%d %H:%M}  {c.kind:9} {c.title}"
        + (f"  [{c.scope}]" if c.scope != "database" else "")
        for c in found.changes
    ]
    if found.more:
        lines.append(f"  ... and {found.more} earlier")
    return lines


def describe_incident(session: Session, incident: Incident) -> str:
    source = session.get_one(DataSource, incident.data_source_id)
    findings = incident_findings(session, incident)
    lines = [
        f"incident {incident.number}: {incident.title}",
        f"  database: {source.name}   status: {incident.status.value}   "
        f"severity: {incident.severity.value}   owner: {incident.owner or 'nobody'}",
        f"  opened:   {incident.created_at.isoformat()} by {incident.created_by}",
    ]
    if incident.ticket_url:
        lines.append(f"  ticket:   {incident.ticket_key} {incident.ticket_url}")
    lines += ["", f"  problems ({len(findings)}):"]
    for f in findings:
        table = ""
        if f.asset_key is not None:
            a = session.get_one(Asset, f.asset_key)
            table = f"  {a.schema_name}.{a.name}"
        lines.append(
            f"    {str(f.id)[:8]}  {f.severity.value:8} {f.status.value:9} {f.title}{table}"
        )
    changes = format_changes(changes_for(session, findings))
    lines += ["", "  what changed just before:", *(changes or ["    nothing Lumida saw"])]
    lines += ["", "  history:"]
    for h in incident.history:
        note = f": {h['note']}" if h.get("note") else ""
        lines.append(f"    {h['at']}  {h['by']:14} {h['action']}{note}")
    return "\n".join(lines)
