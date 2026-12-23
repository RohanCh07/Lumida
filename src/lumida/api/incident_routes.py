"""Incidents, recorded changes and the audit report (0.5), under ``/api/v1``.

- ``GET /incidents`` and ``GET /incidents/{number}``: related problems grouped by the
  nightly run, with what changed just before them.
- ``POST /incidents/{number}``: assign an owner, rename, resolve, reopen (reviewer).
- ``POST /incidents/{number}/ticket``: open a GitHub or Jira issue (``LUMIDA_TICKETS``).
- ``GET|POST /sources/{name}/changes``: what changed lately; a deploy or ETL change sent
  by CI with an API key.
- ``GET /sources/{name}/audit``: the Database Health Audit as an HTML or Markdown file.

Every change is recorded in the incident's own history and in the audit log.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import ValidationError

from lumida.accounts.store import audit
from lumida.api.auth import DB, Reviewer, Viewer
from lumida.api.schemas import (
    AccessChangeOut,
    ChangesOut,
    IncidentAction,
    IncidentDetail,
    IncidentOut,
    NewChange,
    PersonalColumnOut,
    PersonalDataOut,
    ReaderOut,
)
from lumida.api.views import changes_out, incident_detail, incident_out
from lumida.audit.access_render import access_takeaways, access_to_html, access_to_markdown
from lumida.audit.cli import audit_filename
from lumida.audit.render import to_html, to_markdown
from lumida.audit.report import build_audit
from lumida.changes.store import record_change
from lumida.changes.timeline import recent_changes
from lumida.config import Settings, get_settings
from lumida.graph.models import utcnow
from lumida.incidents.store import (
    IncidentError,
    assign,
    get_incident,
    incidents_of,
    rename,
    reopen,
    resolve,
)
from lumida.incidents.tickets import TicketError, open_ticket, ticket_service
from lumida.ingestion.sources import get_source
from lumida.semantic.access import access_report
from lumida.semantic.patterns import KINDS_BY_NAME

router = APIRouter(prefix="/api/v1")
# Opened from the server, a report may use its own inline styles, nothing else.
REPORT_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
              "form-action 'none'; frame-ancestors 'none'")  # fmt: skip
IncidentFilter = Literal["open", "resolved", "all"]


def tickets_offered() -> str | None:
    """ "github" / "jira" when the web app may show "Open a ticket"."""
    try:
        return ticket_service(get_settings())
    except ValidationError:  # settings that can't load (a test app without a store URL)
        return None


@router.get("/incidents")
def incidents(
    session: DB, me: Viewer, status: IncidentFilter = "open", source: str | None = None
) -> list[IncidentOut]:
    """Newest first; every database's, or one's (``source``)."""
    src = get_source(session, source, me.tenant_id) if source else None
    return [incident_out(session, i) for i in incidents_of(session, src, me.tenant_id, status)]


@router.get("/incidents/{number}")
def incident(number: int, session: DB, me: Viewer) -> IncidentDetail:
    return incident_detail(session, get_incident(session, number, me.tenant_id))


@router.post("/incidents/{number}")
def change_incident(number: int, body: IncidentAction, session: DB, me: Reviewer) -> IncidentDetail:
    i = get_incident(session, number, me.tenant_id)
    now, by = utcnow(), me.email
    if body.action == "assign":
        if not body.owner:
            raise IncidentError("say who owns it: an email address")
        assign(session, i, body.owner, by=by, now=now)
    elif body.action == "unassign":
        assign(session, i, None, by=by, now=now)
    elif body.action == "rename":
        rename(session, i, body.title or "", by=by, now=now)
    elif body.action == "resolve":
        resolve(session, i, by=by, now=now, note=body.note)
    else:
        reopen(session, i, by=by, now=now, note=body.note)
    audit(session, me.tenant_id, by, f"incident.{body.action}", i,
          {"number": i.number, "owner": i.owner, "note": body.note})  # fmt: skip
    session.commit()
    return incident_detail(session, i)


@router.post("/incidents/{number}/ticket")
def ticket(number: int, session: DB, me: Reviewer) -> IncidentDetail:
    i = get_incident(session, number, me.tenant_id)
    try:
        settings: Settings = get_settings()
    except ValidationError as exc:
        raise TicketError("tickets are off (Lumida's settings can't be read)") from exc
    url = open_ticket(session, i, settings, by=me.email, now=utcnow())
    audit(session, me.tenant_id, me.email, "incident.ticket", i,
          {"number": i.number, "ticket": i.ticket_key, "url": url})  # fmt: skip
    session.commit()
    return incident_detail(session, i)


# --- changes -------------------------------------------------------------------------------


@router.get("/sources/{name}/changes")
def changes(
    name: str, session: DB, me: Viewer, days: Annotated[float, Query(gt=0, le=90)] = 7
) -> ChangesOut:
    found = recent_changes(session, get_source(session, name, me.tenant_id), utcnow(), days)
    return changes_out(found)


@router.post("/sources/{name}/changes", status_code=201)
def add_change(name: str, body: NewChange, session: DB, me: Reviewer) -> dict[str, str]:
    """For CI after a deploy: ``curl -X POST -H "Authorization: Bearer $KEY" ...``."""
    src = get_source(session, name, me.tenant_id)
    event = record_change(session, src, title=body.title, kind=body.kind, at=body.at,
                          by=me.email, details=dict(body.details))  # fmt: skip
    audit(session, me.tenant_id, me.email, "change.record", src,
          {"kind": event.kind, "title": event.title})  # fmt: skip
    session.commit()
    return {"id": str(event.id), "at": event.at.isoformat()}


# --- the audit report ----------------------------------------------------------------------


@router.get("/sources/{name}/audit")
def audit_report(
    name: str, session: DB, me: Viewer, format: Literal["html", "md"] = "html"
) -> Response:
    """The Database Health Audit, as a file to download and share (no row values in it)."""
    src = get_source(session, name, me.tenant_id)
    report = build_audit(session, src, utcnow())
    if format == "html":
        body, media = to_html(report), "text/html; charset=utf-8"
    else:
        body, media = to_markdown(report), "text/markdown; charset=utf-8"
    filename = audit_filename(src.name, format)
    return Response(
        body,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Security-Policy": REPORT_CSP,
        },
    )


# --- personal data and access (0.6) ------------------------------------------------------------


@router.get("/sources/{name}/personal-data")
def personal_data(name: str, session: DB, me: Viewer) -> PersonalDataOut:
    """Columns holding personal data, who can read each, and who gained access since the
    previous run. From the last run's snapshot; nothing is read from the database here."""
    r = access_report(session, get_source(session, name, me.tenant_id))
    return PersonalDataOut(
        taken_at=r.taken_at, skipped=r.skipped, takeaways=access_takeaways(r),
        columns=[PersonalColumnOut(
            table=c.table, column=c.column, kinds=c.kinds,
            labels=[KINDS_BY_NAME[k].label for k in c.kinds if k in KINDS_BY_NAME],
            sensitive=c.sensitive, everyone=c.everyone, row_security=c.row_security,
            known=c.known,
            readers=[ReaderOut(name=x.name, via=x.via, superuser=x.superuser) for x in c.readers],
        ) for c in r.columns],
        logins=r.logins,
        changes=[AccessChangeOut(column=k, login=n, change="gained") for k, n in r.gained]
        + [AccessChangeOut(column=k, login=n, change="lost") for k, n in r.lost],
        previous_at=r.previous_at,
    )  # fmt: skip


@router.get("/sources/{name}/personal-data/report")
def personal_data_report(
    name: str, session: DB, me: Viewer, format: Literal["html", "md"] = "html"
) -> Response:
    """The personal-data and access report, as a file to hand to a DPO or an auditor."""
    src = get_source(session, name, me.tenant_id)
    r = access_report(session, src)
    if format == "html":
        body, media = access_to_html(r), "text/html; charset=utf-8"
    else:
        body, media = access_to_markdown(r), "text/markdown; charset=utf-8"
    filename = audit_filename(src.name, format, "access")
    return Response(body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Security-Policy": REPORT_CSP,
    })  # fmt: skip
