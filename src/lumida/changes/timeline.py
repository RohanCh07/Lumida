"""What changed just before a problem appeared: the first step towards root cause.

Everything here is read from what Lumida already stored, deterministically (no AI, no
query against the customer's database):

- **schema**: a table created or removed, a column added, removed, retyped or made
  nullable, a primary key, index or declared foreign key changed (the version history);
- **rows**: a table's row count jumping or dropping between two runs (the profiles);
- **scan**: a run that failed or could only read part of the database;
- **recorded**: deploys, ETL changes and migrations a team's CI or a person told Lumida
  about (``change_event``).

For a problem about a table, its own table and the tables linked to it (one hop by
default) are searched, from ``lookback_days`` before the problem was first seen up to that
moment. A change at the same moment counts: a column retyped in tonight's scan is the
likeliest cause of a problem found by tonight's checks.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lumida.changes.settings import DEFAULT_CHANGE_SETTINGS, ChangeSettings
from lumida.graph.models import (
    Asset,
    AssetColumn,
    AssetColumnVersion,
    AssetProfile,
    AssetVersion,
    ChangeEvent,
    DataSource,
    Finding,
    IngestionRun,
    RunStatus,
)
from lumida.graph.queries import get_connected_assets

THIS_TABLE = "this table"
LINKED_TABLE = "linked table"
DATABASE = "database"


@dataclass(frozen=True)
class Change:
    at: datetime
    kind: str  # schema, rows, scan, or a recorded kind (deploy, etl, migration, ...)
    title: str
    table: str | None = None  # schema.table
    scope: str = DATABASE  # this table, linked table, database
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChangeList:
    since: datetime
    until: datetime
    changes: list[Change] = field(default_factory=list)  # most recent first
    more: int = 0  # found beyond ``max_changes``


def changes_before(
    session: Session, finding: Finding, settings: ChangeSettings = DEFAULT_CHANGE_SETTINGS
) -> ChangeList:
    """Changes to the finding's table and its linked tables (or, for a finding about the
    whole database, to every table) shortly before it was first detected."""
    source = session.get_one(DataSource, finding.data_source_id)
    until = finding.first_detected_at
    since = until - timedelta(days=settings.lookback_days)
    scopes: dict[uuid.UUID, str] | None = None
    if finding.asset_key is not None:
        scopes = {finding.asset_key: THIS_TABLE}
        if settings.linked_depth:
            for linked in get_connected_assets(
                session, finding.tenant_id, finding.asset_key,
                max_depth=settings.linked_depth, include_proposed=True,
            ):  # fmt: skip
                scopes.setdefault(linked.asset_key, LINKED_TABLE)
    return changes_between(session, source, since, until, scopes, settings)


def changes_for(
    session: Session,
    findings: Iterable[Finding],
    settings: ChangeSettings = DEFAULT_CHANGE_SETTINGS,
) -> ChangeList | None:
    """One list for several findings (an incident): the changes before the earliest of
    them, around all their tables. None when there are no findings."""
    found = list(findings)
    if not found:
        return None
    first = min(found, key=lambda f: f.first_detected_at)
    source = session.get_one(DataSource, first.data_source_id)
    until = max(f.first_detected_at for f in found)
    since = first.first_detected_at - timedelta(days=settings.lookback_days)
    if any(f.asset_key is None for f in found):
        return changes_between(session, source, since, until, None, settings)
    scopes: dict[uuid.UUID, str] = {f.asset_key: THIS_TABLE for f in found if f.asset_key}
    for f in found:
        if f.asset_key is not None and settings.linked_depth:
            for linked in get_connected_assets(
                session, f.tenant_id, f.asset_key,
                max_depth=settings.linked_depth, include_proposed=True,
            ):  # fmt: skip
                scopes.setdefault(linked.asset_key, LINKED_TABLE)
    return changes_between(session, source, since, until, scopes, settings)


def recent_changes(
    session: Session,
    source: DataSource,
    until: datetime,
    days: float,
    settings: ChangeSettings = DEFAULT_CHANGE_SETTINGS,
) -> ChangeList:
    """Everything that changed in a database over the last ``days`` (the audit report,
    ``lumida changes``)."""
    return changes_between(session, source, until - timedelta(days=days), until, None, settings)


def changes_between(
    session: Session,
    source: DataSource,
    since: datetime,
    until: datetime,
    scopes: dict[uuid.UUID, str] | None,
    settings: ChangeSettings = DEFAULT_CHANGE_SETTINGS,
) -> ChangeList:
    """Changes in ``(since, until]``. ``scopes`` maps the tables to search to how they
    relate to the problem; None = every table of the source (scope "database")."""
    query = select(Asset).where(Asset.data_source_id == source.id)
    if scopes is not None:
        query = query.where(Asset.asset_key.in_(scopes))
    assets = {a.asset_key: a for a in session.scalars(query)}
    scope_of = (
        (lambda key: scopes.get(key, DATABASE)) if scopes is not None else (lambda _key: DATABASE)
    )

    found: list[Change] = []
    if assets:
        baseline = session.scalar(
            select(func.min(Asset.first_seen_at)).where(Asset.data_source_id == source.id)
        )
        found += _table_changes(assets, baseline, since, until, scope_of)
        found += _column_changes(session, assets, since, until, scope_of)
        found += _structure_changes(session, assets, since, until, scope_of)
        found += _row_jumps(session, assets, since, until, scope_of, settings)
    found += _scan_problems(session, source, since, until)
    found += _recorded(session, source, since, until)
    found.sort(key=lambda c: (c.at, _KIND_ORDER.get(c.kind, 9), c.title), reverse=True)
    kept = found[: settings.max_changes]
    return ChangeList(since=since, until=until, changes=kept, more=len(found) - len(kept))


# Same moment: show the schema change before the row jump it probably caused.
_KIND_ORDER = {"rows": 0, "scan": 1, "schema": 2}


def _ref(asset: Asset) -> str:
    return f"{asset.schema_name}.{asset.name}"


def _within(at: datetime | None, since: datetime, until: datetime) -> bool:
    return at is not None and since < at <= until


def _table_changes(
    assets: dict[uuid.UUID, Asset],
    baseline: datetime | None,
    since: datetime,
    until: datetime,
    scope_of: Any,
) -> list[Change]:
    out = []
    for a in assets.values():
        # Tables seen by the very first scan were not "created"; they were already there.
        if (
            baseline is not None
            and a.first_seen_at > baseline
            and _within(a.first_seen_at, since, until)
        ):
            out.append(
                Change(
                    a.first_seen_at,
                    "schema",
                    f"Table {_ref(a)} appeared",
                    _ref(a),
                    scope_of(a.asset_key),
                    {"change": "table_added"},
                )
            )
        if a.deleted_at is not None and _within(a.deleted_at, since, until):
            out.append(
                Change(
                    a.deleted_at,
                    "schema",
                    f"Table {_ref(a)} disappeared",
                    _ref(a),
                    scope_of(a.asset_key),
                    {"change": "table_removed"},
                )
            )
    return out  # fmt: skip


def _column_changes(
    session: Session,
    assets: dict[uuid.UUID, Asset],
    since: datetime,
    until: datetime,
    scope_of: Any,
) -> list[Change]:
    out = []
    columns = session.scalars(select(AssetColumn).where(AssetColumn.asset_key.in_(assets))).all()
    for c in columns:
        a = assets[c.asset_key]
        where = f"{_ref(a)}.{c.name}"
        if c.first_seen_at > a.first_seen_at and _within(c.first_seen_at, since, until):
            out.append(
                Change(
                    c.first_seen_at,
                    "schema",
                    f"Column {where} was added",
                    _ref(a),
                    scope_of(a.asset_key),
                    {"change": "column_added", "column": c.name},
                )
            )
        if (
            c.deleted_at is not None
            and _within(c.deleted_at, since, until)
            and (c.deleted_at != a.deleted_at)
        ):
            out.append(
                Change(
                    c.deleted_at,
                    "schema",
                    f"Column {where} was removed",
                    _ref(a),
                    scope_of(a.asset_key),
                    {"change": "column_removed", "column": c.name},
                )
            )
    by_key = {c.column_key: c for c in columns}
    versions = session.scalars(
        select(AssetColumnVersion).where(
            AssetColumnVersion.column_key.in_(by_key),
            AssetColumnVersion.valid_from > since,
            AssetColumnVersion.valid_from <= until,
        )
    ).all()
    for v in versions:
        before = session.scalar(
            select(AssetColumnVersion)
            .where(AssetColumnVersion.column_key == v.column_key,
                   AssetColumnVersion.valid_from < v.valid_from)
            .order_by(AssetColumnVersion.valid_from.desc())
            .limit(1)
        )  # fmt: skip
        if before is None or before.valid_to is None:
            continue  # the column's first version (added, handled above)
        c = by_key[v.column_key]
        a = assets[c.asset_key]
        where = f"{_ref(a)}.{c.name}"
        if before.native_type != v.native_type:
            out.append(
                Change(
                    v.valid_from,
                    "schema",
                    f"Column {where} changed type from {before.native_type} to {v.native_type}",
                    _ref(a),
                    scope_of(a.asset_key),
                    {
                        "change": "column_type",
                        "column": c.name,
                        "from": before.native_type,
                        "to": v.native_type,
                    },
                )
            )
        if before.is_nullable != v.is_nullable:
            now = "now allows NULL" if v.is_nullable else "no longer allows NULL"
            out.append(
                Change(
                    v.valid_from,
                    "schema",
                    f"Column {where} {now}",
                    _ref(a),
                    scope_of(a.asset_key),
                    {"change": "column_nullable", "column": c.name, "nullable": v.is_nullable},
                )
            )
        if before.default_expr != v.default_expr:
            out.append(
                Change(
                    v.valid_from,
                    "schema",
                    f"Default of column {where} changed",
                    _ref(a),
                    scope_of(a.asset_key),
                    {"change": "column_default", "column": c.name},
                )
            )
    return out  # fmt: skip


def _names(items: list[dict[str, Any]]) -> set[str]:
    return {str(i.get("name") or ",".join(i.get("columns", []))) for i in items}


def _structure_changes(
    session: Session,
    assets: dict[uuid.UUID, Asset],
    since: datetime,
    until: datetime,
    scope_of: Any,
) -> list[Change]:
    out = []
    versions = session.scalars(
        select(AssetVersion).where(
            AssetVersion.asset_key.in_(assets),
            AssetVersion.valid_from > since,
            AssetVersion.valid_from <= until,
        )
    ).all()
    for v in versions:
        before = session.scalar(
            select(AssetVersion)
            .where(AssetVersion.asset_key == v.asset_key, AssetVersion.valid_from < v.valid_from)
            .order_by(AssetVersion.valid_from.desc())
            .limit(1)
        )
        if before is None or before.valid_to is None:
            continue
        a = assets[v.asset_key]
        ref, scope = _ref(a), scope_of(a.asset_key)
        if before.primary_key != v.primary_key:
            old = ", ".join(before.primary_key) or "none"
            new = ", ".join(v.primary_key) or "none"
            out.append(Change(v.valid_from, "schema",
                              f"Primary key of {ref} changed from ({old}) to ({new})", ref, scope,
                              {"change": "primary_key", "from": before.primary_key,
                               "to": v.primary_key}))  # fmt: skip
        for label, key, old_items, new_items in (
            ("Indexes", "indexes", before.indexes, v.indexes),
            ("Declared foreign keys", "foreign_keys", before.foreign_keys, v.foreign_keys),
        ):
            added = sorted(_names(new_items) - _names(old_items))
            removed = sorted(_names(old_items) - _names(new_items))
            if not added and not removed:
                continue
            words = [f"added {', '.join(added)}" if added else "",
                     f"removed {', '.join(removed)}" if removed else ""]  # fmt: skip
            out.append(
                Change(
                    v.valid_from,
                    "schema",
                    f"{label} of {ref} changed: {'; '.join(w for w in words if w)}",
                    ref,
                    scope,
                    {"change": key, "added": added, "removed": removed},
                )
            )
    return out


def _row_jumps(
    session: Session,
    assets: dict[uuid.UUID, Asset],
    since: datetime,
    until: datetime,
    scope_of: Any,
    settings: ChangeSettings,
) -> list[Change]:
    # One window further back, so the first run inside the window has a "before".
    earliest = since - (until - since)
    profiles = session.execute(
        select(AssetProfile.asset_key, AssetProfile.measured_at, AssetProfile.row_count)
        .where(
            AssetProfile.asset_key.in_(assets),
            AssetProfile.measured_at > earliest,
            AssetProfile.measured_at <= until,
            AssetProfile.row_count.is_not(None),
        )
        .order_by(AssetProfile.asset_key, AssetProfile.measured_at)
    ).all()
    out = []
    previous: dict[uuid.UUID, int] = {}
    for key, at, counted in profiles:
        if counted is None:  # filtered above; narrows the type
            continue
        rows = counted
        old = previous.get(key)
        previous[key] = rows
        if old is None or not _within(at, since, until):
            continue
        moved = rows - old
        share = abs(moved) / max(old, 1)
        if abs(moved) < settings.row_jump_min_rows or share < settings.row_jump_share:
            continue
        a = assets[key]
        pct = f"{moved / max(old, 1):+.0%}" if old else "from empty"
        out.append(Change(at, "rows", f"Rows of {_ref(a)} went from {old:,} to {rows:,} ({pct})",
                          _ref(a), scope_of(key), {"from": old, "to": rows}))  # fmt: skip
    return out


def _scan_problems(
    session: Session, source: DataSource, since: datetime, until: datetime
) -> list[Change]:
    runs = session.scalars(
        select(IngestionRun).where(
            IngestionRun.data_source_id == source.id,
            IngestionRun.status.in_([RunStatus.FAILED, RunStatus.PARTIAL]),
            IngestionRun.started_at > since,
            IngestionRun.started_at <= until,
        )
    ).all()
    out = []
    for r in runs:
        what = "failed" if r.status is RunStatus.FAILED else "could only read part of the database"
        error = f": {r.error_message[:200]}" if r.error_message else ""
        out.append(Change(r.started_at, "scan", f"A scan {what}{error}", None, DATABASE,
                          {"run_id": str(r.id), "status": r.status.value}))  # fmt: skip
    return out


def _recorded(
    session: Session, source: DataSource, since: datetime, until: datetime
) -> list[Change]:
    events = session.scalars(
        select(ChangeEvent).where(
            ChangeEvent.data_source_id == source.id,
            ChangeEvent.at > since,
            ChangeEvent.at <= until,
        )
    ).all()
    return [
        Change(e.at, e.kind, e.title, None, DATABASE, {**e.details, "recorded_by": e.recorded_by})
        for e in events
    ]
