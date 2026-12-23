"""Group related problems into incidents, after each run (the ``incidents`` step).

A night where one load went wrong can raise ten problems on five tables: a volume drop, a
freshness miss, orphans in the children. People fix that once, so Lumida files it once:

1. **Which problems:** active ones not in an incident yet, at or above ``min_severity``
   (default medium, as for alerts; low ones like an unindexed column stay on their own).
2. **What belongs together:** problems on the same table, or on tables linked by a known
   relationship (declared, confirmed or proposed; never rejected). Problems about the
   whole database form one group.
3. **New or existing:** a group joins an *open* incident that already covers one of its
   tables (or a linked table) and is still forming: its newest problem appeared within
   ``join_open_days`` (default one day: tonight's run or last night's). A problem that has
   sat there for weeks doesn't pull tonight's new problems into its incident. Otherwise
   the group becomes a new incident, numbered per tenant ("incident 12").
4. **Keeping incidents true:** an incident's severity is its worst active problem; when
   every problem in it is resolved or rejected it resolves itself, and if one of them
   becomes active again it reopens.

Deterministic, no AI: the same findings always make the same incidents.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from lumida.alerting.router import SEVERITY_RANK
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    Asset,
    DataSource,
    Finding,
    Incident,
    IncidentStatus,
    Severity,
)
from lumida.graph.queries import get_connected_assets

SYSTEM_ACTOR = "lumida"
DATABASE_WIDE = uuid.UUID(int=0)  # the "table" of problems about the whole database


class IncidentSettings(BaseModel):
    min_severity: Severity = Severity.MEDIUM
    # An open incident takes newcomers while its newest problem is at most this old.
    join_open_days: float = Field(1.0, ge=0)
    linked_depth: int = Field(1, ge=0, le=3)  # tables this many links apart group together


DEFAULT_INCIDENT_SETTINGS = IncidentSettings()


@dataclass
class GroupingResult:
    created: list[Incident] = field(default_factory=list)
    joined: int = 0  # problems added to incidents that were already open
    grouped: int = 0  # problems placed in an incident this run
    resolved: int = 0
    reopened: int = 0

    def summary(self) -> str:
        if not (self.created or self.joined or self.resolved or self.reopened):
            return "no change to incidents"
        new = len(self.created)
        joined = f"{self.joined} problem{'s' if self.joined != 1 else ''} joined open ones"
        parts = [f"{new} new incident{'s' if new != 1 else ''}", joined]
        if self.resolved:
            parts.append(f"{self.resolved} resolved")
        if self.reopened:
            parts.append(f"{self.reopened} reopened")
        return ", ".join(parts)


def group_findings(
    session: Session,
    source: DataSource,
    now: datetime,
    settings: IncidentSettings = DEFAULT_INCIDENT_SETTINGS,
) -> GroupingResult:
    result = GroupingResult()
    threshold = SEVERITY_RANK[settings.min_severity]
    candidates = [
        f
        for f in session.scalars(
            select(Finding)
            .where(
                Finding.data_source_id == source.id,
                Finding.status.in_(ACTIVE_FINDING_STATUSES),
                Finding.incident_id.is_(None),
            )
            .order_by(Finding.first_detected_at, Finding.id)
        )
        if SEVERITY_RANK[f.severity] <= threshold
    ]
    if candidates:
        _lock_numbers(session, source.tenant_id)
        links = _Links(session, source.tenant_id, settings.linked_depth)
        open_incidents = _joinable(session, source, now, settings)
        for tables, members in _groups(candidates, links):
            incident = _matching(open_incidents, tables, links)
            if incident is None:
                incident = _new_incident(session, source, members, now)
                open_incidents.append((incident, set(tables)))
                result.created.append(incident)
            else:
                result.joined += len(members)
                _note(incident, now, SYSTEM_ACTOR, "grouped",
                      f"{_count(len(members))} added by the run")  # fmt: skip
                for entry in open_incidents:
                    if entry[0] is incident:
                        entry[1].update(tables)
            for f in members:
                f.incident_id = incident.id
            result.grouped += len(members)
            _retitle(session, incident)
        session.flush()

    for incident in _to_refresh(session, source):
        before = incident.status
        refresh_incident(session, incident, now)
        if before is IncidentStatus.OPEN and incident.status is IncidentStatus.RESOLVED:
            result.resolved += 1
        elif before is IncidentStatus.RESOLVED and incident.status is IncidentStatus.OPEN:
            result.reopened += 1
    session.flush()
    return result


def refresh_incident(
    session: Session, incident: Incident, now: datetime, actor: str = SYSTEM_ACTOR
) -> None:
    """Severity = worst active problem; resolve when none is active, reopen when one is."""
    findings = incident_findings(session, incident)
    active = [f for f in findings if f.status in ACTIVE_FINDING_STATUSES]
    if active:
        worst = min(active, key=lambda f: SEVERITY_RANK[f.severity]).severity
        if worst != incident.severity:
            incident.severity = worst
            incident.updated_at = now
        if incident.status is IncidentStatus.RESOLVED:
            incident.status = IncidentStatus.OPEN
            incident.resolved_at = None
            _note(incident, now, actor, "reopened", "a problem in it is active again")
    elif incident.status is IncidentStatus.OPEN and findings:
        incident.status = IncidentStatus.RESOLVED
        incident.resolved_at = now
        _note(incident, now, actor, "resolved", "every problem in it is resolved or rejected")


def after_review(session: Session, finding: Finding, now: datetime, actor: str) -> None:
    """A person changed a problem's status: keep its incident true straight away (resolve it
    when this was its last active problem, reopen it when the problem is back)."""
    if finding.incident_id is not None:
        refresh_incident(session, session.get_one(Incident, finding.incident_id), now, actor)
        session.flush()


def incident_findings(session: Session, incident: Incident) -> list[Finding]:
    return list(
        session.scalars(
            select(Finding)
            .where(Finding.incident_id == incident.id)
            .order_by(Finding.first_detected_at, Finding.id)
        )
    )


def _note(incident: Incident, now: datetime, by: str, action: str, note: str | None) -> None:
    incident.history = [
        *incident.history,
        {"at": now.isoformat(), "by": by, "action": action, "note": note},
    ]
    incident.updated_at = now


def _count(n: int) -> str:
    return f"{n} problem" if n == 1 else f"{n} problems"


# --- which problems belong together --------------------------------------------------------


class _Links:
    """Tables linked to a table (cached for one grouping)."""

    def __init__(self, session: Session, tenant_id: uuid.UUID, depth: int) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._depth = depth
        self._cache: dict[uuid.UUID, set[uuid.UUID]] = {}

    def of(self, table: uuid.UUID) -> set[uuid.UUID]:
        if table == DATABASE_WIDE or self._depth == 0:
            return set()
        if table not in self._cache:
            self._cache[table] = {
                a.asset_key
                for a in get_connected_assets(
                    self._session,
                    self._tenant_id,
                    table,
                    max_depth=self._depth,
                    include_proposed=True,
                )
            }
        return self._cache[table]


def _table(f: Finding) -> uuid.UUID:
    return f.asset_key or DATABASE_WIDE


def _groups(findings: list[Finding], links: _Links) -> list[tuple[set[uuid.UUID], list[Finding]]]:
    """Connected groups of findings: same table, or tables linked to each other."""
    tables = sorted({_table(f) for f in findings})
    parent = {t: t for t in tables}

    def find(t: uuid.UUID) -> uuid.UUID:
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t

    for t in tables:
        for other in links.of(t):
            if other in parent:
                a, b = find(t), find(other)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    members: dict[uuid.UUID, list[Finding]] = defaultdict(list)
    covered: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for f in findings:
        root = find(_table(f))
        members[root].append(f)
        covered[root].add(_table(f))
    # Oldest problem first, so incident numbers follow the order problems appeared.
    order = sorted(members, key=lambda r: (members[r][0].first_detected_at, str(members[r][0].id)))
    return [(covered[r], members[r]) for r in order]


def _joinable(
    session: Session, source: DataSource, now: datetime, settings: IncidentSettings
) -> list[tuple[Incident, set[uuid.UUID]]]:
    since = now - timedelta(days=settings.join_open_days)
    incidents = session.scalars(
        select(Incident)
        .where(Incident.data_source_id == source.id, Incident.status == IncidentStatus.OPEN)
        .order_by(Incident.number.desc())
    ).all()
    joinable = []
    for i in incidents:
        members = incident_findings(session, i)
        if members and max(f.first_detected_at for f in members) >= since:
            joinable.append((i, {_table(f) for f in members}))
    return joinable


def _matching(
    open_incidents: list[tuple[Incident, set[uuid.UUID]]],
    tables: set[uuid.UUID],
    links: _Links,
) -> Incident | None:
    near = set(tables)
    for t in tables:
        near |= links.of(t)
    for incident, covered in open_incidents:
        if covered & near:
            return incident
    return None


def _to_refresh(session: Session, source: DataSource) -> list[Incident]:
    """Open incidents, and resolved ones holding a problem that is active again."""
    reactivated = (
        select(Finding.incident_id)
        .where(Finding.incident_id.is_not(None), Finding.status.in_(ACTIVE_FINDING_STATUSES))
        .scalar_subquery()
    )
    return list(
        session.scalars(
            select(Incident).where(
                Incident.data_source_id == source.id,
                (Incident.status == IncidentStatus.OPEN) | Incident.id.in_(reactivated),
            )
        )
    )


# --- a new incident ------------------------------------------------------------------------


def _lock_numbers(session: Session, tenant_id: uuid.UUID) -> None:
    """Incident numbers are per tenant; two databases grouping at the same moment must
    not take the same number. Released when the transaction ends."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"lumida.incident_number.{tenant_id}"},
    )


def next_number(session: Session, tenant_id: uuid.UUID) -> int:
    latest = session.scalar(
        select(func.max(Incident.number)).where(Incident.tenant_id == tenant_id)
    )
    return (latest or 0) + 1


def _new_incident(
    session: Session, source: DataSource, members: list[Finding], now: datetime
) -> Incident:
    worst = min(members, key=lambda f: SEVERITY_RANK[f.severity]).severity
    incident = Incident(
        tenant_id=source.tenant_id, data_source_id=source.id,
        number=next_number(session, source.tenant_id), title=incident_title(session, members),
        status=IncidentStatus.OPEN, severity=worst, created_at=now, created_by=SYSTEM_ACTOR,
        updated_at=now, history=[],
    )  # fmt: skip
    _note(incident, now, SYSTEM_ACTOR, "opened", f"{_count(len(members))} grouped by the run")
    session.add(incident)
    session.flush()
    return incident


def _retitle(session: Session, incident: Incident) -> None:
    """Keep a title Lumida wrote true as problems join; a title a person chose stays."""
    if any(h["action"] == "renamed" for h in incident.history):
        return
    session.flush()
    members = incident_findings(session, incident)
    if members:
        incident.title = incident_title(session, members)


def incident_title(session: Session, members: list[Finding]) -> str:
    """One problem: its own title. Several: where they are ("4 problems around
    shop.orders and 2 linked tables")."""
    if len(members) == 1:
        return members[0].title[:500]
    per_table: dict[uuid.UUID, int] = defaultdict(int)
    for f in members:
        per_table[_table(f)] += 1
    if set(per_table) == {DATABASE_WIDE}:
        return f"{len(members)} problems across the database"
    tables = [t for t in per_table if t != DATABASE_WIDE]
    main = max(tables, key=lambda t: (per_table[t], str(t)))
    asset = session.get_one(Asset, main)
    others = len(tables) - 1
    more = f" and {others} linked table{'s' if others > 1 else ''}" if others else ""
    return f"{len(members)} problems around {asset.schema_name}.{asset.name}{more}"[:500]
