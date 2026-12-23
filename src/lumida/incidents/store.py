"""What people do with an incident: give it an owner, rename it, resolve or reopen it.
The CLI (``lumida incident ...``) and the API call the same functions."""

import re
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from lumida.detection.recording import active_finding, change_status
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    DataSource,
    FindingStatus,
    Incident,
    IncidentStatus,
)
from lumida.incidents.grouping import _note, incident_findings, refresh_incident

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_TITLE = 500


class IncidentError(ValueError):
    """A change that can't be made as asked (shown as one line / HTTP 409)."""


class IncidentNotFoundError(LookupError):
    pass


def incidents_of(
    session: Session, source: DataSource | None, tenant_id: uuid.UUID, status: str = "open"
) -> list[Incident]:
    """Newest first. ``status``: open, resolved or all."""
    query = select(Incident).where(Incident.tenant_id == tenant_id)
    if source is not None:
        query = query.where(Incident.data_source_id == source.id)
    if status != "all":
        query = query.where(Incident.status == IncidentStatus(status))
    return list(session.scalars(query.order_by(Incident.number.desc())))


def get_incident(session: Session, number: int, tenant_id: uuid.UUID | None = None) -> Incident:
    """By its number, in ``tenant_id`` (the API) or in the only tenant that has one (CLI)."""
    query = select(Incident).where(Incident.number == number)
    if tenant_id is not None:
        query = query.where(Incident.tenant_id == tenant_id)
    found = session.scalars(query).all()
    if len(found) != 1:
        raise IncidentNotFoundError(f"no incident {number}")
    return found[0]


def assign(session: Session, incident: Incident, owner: str | None, *, by: str,
           now: datetime) -> None:  # fmt: skip
    """``owner`` = an email (anyone: they needn't have a Lumida login); None = nobody."""
    if owner is not None:
        owner = owner.strip().lower()
        if not EMAIL.match(owner) or len(owner) > 320:
            raise IncidentError(f"{owner!r} doesn't look like an email address")
    if owner == incident.owner:
        return
    incident.owner = owner
    _note(incident, now, by, "assigned" if owner else "unassigned", owner)
    session.flush()


def rename(session: Session, incident: Incident, title: str, *, by: str, now: datetime) -> None:
    title = title.strip()
    if not title or len(title) > MAX_TITLE:
        raise IncidentError(f"a title is 1 to {MAX_TITLE} characters")
    if title != incident.title:
        _note(incident, now, by, "renamed", f"from: {incident.title}")
        incident.title = title
        session.flush()


def resolve(
    session: Session, incident: Incident, *, by: str, now: datetime, note: str | None = None
) -> int:
    """Resolve the incident and every active problem in it (a problem that comes back
    later is new, and opens a new incident). Returns how many problems were resolved."""
    if incident.status is IncidentStatus.RESOLVED:
        raise IncidentError(f"incident {incident.number} is already resolved")
    resolved = 0
    for f in incident_findings(session, incident):
        if f.status in ACTIVE_FINDING_STATUSES:
            change_status(session, f, FindingStatus.RESOLVED, actor=by, now=now,
                          note=note or f"resolved with incident {incident.number}")  # fmt: skip
            resolved += 1
    incident.status = IncidentStatus.RESOLVED
    incident.resolved_at = now
    _note(incident, now, by, "resolved", note)
    session.flush()
    return resolved


def reopen(
    session: Session, incident: Incident, *, by: str, now: datetime, note: str | None = None
) -> int:
    """Reopen the incident and the problems resolved with it (not the rejected ones: a
    person said those aren't problems). Returns how many problems were reopened."""
    if incident.status is IncidentStatus.OPEN:
        raise IncidentError(f"incident {incident.number} is already open")
    reopened = 0
    for f in incident_findings(session, incident):
        # Skipped when the same problem was found again since (it is active as a new finding).
        if f.status is FindingStatus.RESOLVED and not active_finding(
            session, f.tenant_id, f.fingerprint
        ):
            change_status(session, f, FindingStatus.OPEN, actor=by, now=now,
                          note=note or f"reopened with incident {incident.number}")  # fmt: skip
            reopened += 1
    incident.status = IncidentStatus.OPEN
    incident.resolved_at = None
    _note(incident, now, by, "reopened", note)
    refresh_incident(session, incident, now, by)
    session.flush()
    return reopened
