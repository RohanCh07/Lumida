"""Who can read personal data (0.6): the columns the personal-data check found, joined
with the database's own roles and grants.

Runs inside the ``semantic`` step. It reads only the database's catalog (role names,
memberships, SELECT grants), never data, and stores one snapshot per run, so the report can
say who gained access since the last run. Two deterministic checks:

- ``pii_public_access``: everyone (``PUBLIC``) can read a column holding personal data;
- ``pii_wide_access``: more than ``wide_access_max_readers`` logins (superusers aside) can
  read a column holding a *sensitive* kind (card numbers, national ids, IBANs).
"""

import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from lumida.detection.recording import latest_run_id, record_finding, resolve_finding
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    AccessSnapshot,
    Asset,
    AssetColumn,
    ColumnProfile,
    DataSource,
    Finding,
    FindingCategory,
    finding_fingerprint,
    utcnow,
)
from lumida.ingestion.base import GrantReading, TableGrants
from lumida.ingestion.scan import AdapterFactory, open_adapter
from lumida.semantic.patterns import KINDS_BY_NAME
from lumida.semantic.settings import DEFAULT_SEMANTIC_SETTINGS, SemanticSettings

PII_PUBLIC_ACCESS = "pii_public_access"
PII_WIDE_ACCESS = "pii_wide_access"
PUBLIC = "PUBLIC"
READ_ALL = "pg_read_all_data"


@dataclass(frozen=True)
class Reader:
    name: str
    via: str  # in words: "superuser", "owner", "granted", "through role analysts", ...
    superuser: bool = False


@dataclass
class ColumnAccess:
    table: str
    column: str
    kinds: list[str]
    sensitive: bool
    readers: list[Reader] = field(default_factory=list)  # logins that can read it
    everyone: bool = False  # granted to PUBLIC
    row_security: bool = False
    known: bool = True  # False = the table's grants weren't readable
    asset_key: uuid.UUID | None = None
    column_key: uuid.UUID | None = None

    @property
    def ordinary_readers(self) -> list[Reader]:
        return [r for r in self.readers if not r.superuser]

    def as_json(self) -> dict[str, Any]:
        return {
            "table": self.table, "column": self.column, "kinds": self.kinds,
            "sensitive": self.sensitive, "everyone": self.everyone,
            "row_security": self.row_security, "known": self.known,
            "readers": [{"name": r.name, "via": r.via, "superuser": r.superuser}
                        for r in self.readers],
        }  # fmt: skip

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "ColumnAccess":
        return cls(
            table=d["table"], column=d["column"], kinds=list(d["kinds"]),
            sensitive=bool(d["sensitive"]), everyone=bool(d["everyone"]),
            row_security=bool(d.get("row_security")), known=bool(d.get("known", True)),
            readers=[Reader(r["name"], r["via"], bool(r.get("superuser"))) for r in d["readers"]],
        )  # fmt: skip


@dataclass
class AccessResult:
    columns: list[ColumnAccess] = field(default_factory=list)
    skipped: str | None = None
    opened: int = 0
    refreshed: int = 0
    resolved: int = 0

    def summary(self) -> str:
        if self.skipped:
            return f"access: unknown ({self.skipped})"
        public = sum(c.everyone for c in self.columns)
        return (
            f"access: {len(self.columns)} personal-data columns, {public} readable by everyone; "
            f"+{self.opened} new, {self.refreshed} still there, -{self.resolved} resolved"
        )


def _closure(start: str, member_of: dict[str, tuple[str, ...]]) -> set[str]:
    seen = {start}
    queue = deque([start])
    while queue:
        for parent in member_of.get(queue.popleft(), ()):
            if parent not in seen:
                seen.add(parent)
                queue.append(parent)
    return seen


def who_can_read(reading: GrantReading, grants: TableGrants, column: str) -> list[Reader]:
    """The logins that can SELECT ``column`` of the table, and how (first reason found)."""
    member_of = {r.name: r.member_of for r in reading.roles}
    column_grants = set(grants.column_readers.get(column, ()))
    table_grants = set(grants.readers)
    granted = (table_grants | column_grants) - {PUBLIC}
    everyone = PUBLIC in table_grants or PUBLIC in column_grants
    found = []
    for role in sorted(reading.roles, key=lambda r: r.name):
        if not role.can_login or role.name.startswith("pg_"):
            continue
        chain = _closure(role.name, member_of)
        via: str | None
        if role.superuser:
            via = "superuser"
        elif grants.owner == role.name:
            via = "owner"
        elif grants.owner in chain:
            via = f"member of the owner, {grants.owner}"
        elif role.name in table_grants:
            via = "granted"
        elif role.name in column_grants:
            via = "granted on this column"
        elif through := sorted(granted & chain):
            via = f"through role {through[0]}"
        elif READ_ALL in chain:
            via = READ_ALL
        elif everyone:
            via = "everyone (PUBLIC)"
        else:
            via = None
        if via is not None:
            found.append(Reader(role.name, via, role.superuser))
    return found


def personal_data_columns(session: Session, source: DataSource) -> list[ColumnAccess]:
    """Columns holding personal data at the latest run (the PII map), plus columns with an
    open "personal data where the name doesn't say so" problem."""
    run_id = latest_run_id(session, source)
    kinds: dict[uuid.UUID, set[str]] = {}
    where: dict[uuid.UUID, tuple[uuid.UUID, str, str]] = {}
    if run_id is not None:
        rows = session.execute(
            select(ColumnProfile.extra, AssetColumn.column_key, AssetColumn.name,
                   Asset.asset_key, Asset.schema_name, Asset.name)
            .join(AssetColumn, AssetColumn.column_key == ColumnProfile.column_key)
            .join(Asset, Asset.asset_key == AssetColumn.asset_key)
            .where(ColumnProfile.ingestion_run_id == run_id, Asset.data_source_id == source.id,
                   Asset.deleted_at.is_(None), AssetColumn.deleted_at.is_(None))
        ).all()  # fmt: skip
        for extra, column_key, column, asset_key, schema, table in rows:
            if extra.get("pii"):
                kinds.setdefault(column_key, set()).update(extra["pii"])
                where[column_key] = (asset_key, f"{schema}.{table}", column)
    unexpected = session.execute(
        select(Finding.evidence, Finding.column_key, AssetColumn.name, Asset.asset_key,
               Asset.schema_name, Asset.name)
        .join(AssetColumn, AssetColumn.column_key == Finding.column_key)
        .join(Asset, Asset.asset_key == AssetColumn.asset_key)
        .where(Finding.data_source_id == source.id, Finding.check_name == "pii_unexpected",
               Finding.status.in_(ACTIVE_FINDING_STATUSES))
    ).all()  # fmt: skip
    for evidence, column_key, column, asset_key, schema, table in unexpected:
        if column_key is not None and evidence.get("kind"):
            kinds.setdefault(column_key, set()).add(evidence["kind"])
            where[column_key] = (asset_key, f"{schema}.{table}", column)
    out = []
    for column_key, found in kinds.items():
        asset_key, table, column = where[column_key]
        known = sorted(k for k in found if k in KINDS_BY_NAME)
        out.append(ColumnAccess(table=table, column=column, kinds=known,
                                sensitive=any(KINDS_BY_NAME[k].sensitive for k in known),
                                asset_key=asset_key, column_key=column_key))  # fmt: skip
    return sorted(out, key=lambda c: (c.table, c.column))


def check_access(
    session: Session,
    source: DataSource,
    *,
    adapter_factory: AdapterFactory = open_adapter,
    now: datetime | None = None,
    settings: SemanticSettings = DEFAULT_SEMANTIC_SETTINGS,
) -> AccessResult:
    now = now or utcnow()
    result = AccessResult(columns=personal_data_columns(session, source))
    run_id = latest_run_id(session, source)
    if not result.columns:
        _snapshot(session, source, run_id, now, result)
        return result
    with adapter_factory(source) as adapter:
        reader = getattr(adapter, "read_grants", None)
        if reader is None:
            reading = GrantReading(roles=[], tables=[], skipped="not supported by this adapter")
        else:
            try:
                reading = reader(sorted({c.table for c in result.columns}))
            except DBAPIError as exc:
                first = str(exc.orig or exc).splitlines()[0][:200]
                reading = GrantReading(roles=[], tables=[], skipped=f"grants not readable: {first}")
    if reading.skipped:
        result.skipped = reading.skipped
        for c in result.columns:
            c.known = False
        _snapshot(session, source, run_id, now, result)
        return result  # unknown is not "nobody": nothing opened, nothing resolved

    by_table = {t.table: t for t in reading.tables}
    for c in result.columns:
        grants = by_table.get(c.table)
        if grants is None:
            c.known = False
            continue
        c.readers = who_can_read(reading, grants, c.column)
        c.everyone = PUBLIC in grants.readers or PUBLIC in grants.column_readers.get(c.column, ())
        c.row_security = grants.row_security
        _judge(session, source, c, settings, now, run_id, result)
    _snapshot(session, source, run_id, now, result)
    return result


def _judge(
    session: Session,
    source: DataSource,
    c: ColumnAccess,
    settings: SemanticSettings,
    now: datetime,
    run_id: uuid.UUID | None,
    result: AccessResult,
) -> None:
    labels = ", ".join(KINDS_BY_NAME[k].label for k in c.kinds) or "personal data"
    where = f"{c.table}.{c.column}"
    ordinary = c.ordinary_readers
    checks: list[tuple[str, bool, str, str, Any]] = [
        (
            PII_PUBLIC_ACCESS,
            c.everyone,
            f"Everyone who can log in can read {where} ({labels})",
            f"{where} holds {labels}, and SELECT on it is granted to PUBLIC, so every login "
            f"of this database can read it ({len(ordinary)} today, superusers aside). Revoke "
            "the PUBLIC grant and grant a role that only the people who need it belong to."
            + (" Row-level security is on, which limits the rows each login sees."
               if c.row_security else ""),
            settings.severity_public_access,
        ),
        (
            PII_WIDE_ACCESS,
            c.sensitive and len(ordinary) > settings.wide_access_max_readers,
            f"{len(ordinary)} logins can read {where} ({labels})",
            f"{where} holds {labels}, and {len(ordinary)} logins (superusers aside) can read "
            f"it, more than {settings.wide_access_max_readers}. Each one is a way in for a "
            "leak. Check that every one of them needs it: "
            + ", ".join(f"{r.name} ({r.via})" for r in ordinary[:12])
            + ("…" if len(ordinary) > 12 else "") + ".",
            settings.severity_wide_access,
        ),
    ]  # fmt: skip
    for check, broken, title, description, severity in checks:
        fp = finding_fingerprint(check, c.column_key, "access")
        if broken:
            _, created = record_finding(
                session, source=source, fingerprint=fp, category=FindingCategory.SEMANTIC,
                check_name=check, severity=severity, title=title, description=description,
                evidence={"kinds": c.kinds, "everyone": c.everyone,
                          "logins_can_read": len(ordinary),
                          "readers": [f"{r.name} ({r.via})" for r in c.readers][:50],
                          "row_security": c.row_security},
                now=now, run_id=run_id, asset_key=c.asset_key, column_key=c.column_key,
            )  # fmt: skip
            if created:
                result.opened += 1
            else:
                result.refreshed += 1
        elif resolve_finding(session, source.tenant_id, fp, now):
            result.resolved += 1


def _snapshot(
    session: Session,
    source: DataSource,
    run_id: uuid.UUID | None,
    now: datetime,
    result: AccessResult,
) -> None:
    session.add(AccessSnapshot(tenant_id=source.tenant_id, data_source_id=source.id,
                               ingestion_run_id=run_id, taken_at=now,
                               columns=[c.as_json() for c in result.columns],
                               skipped=result.skipped))  # fmt: skip
    session.flush()


# --- reading it back, for the report ----------------------------------------------------------


@dataclass
class AccessReport:
    source: str
    taken_at: datetime | None
    columns: list[ColumnAccess]
    skipped: str | None
    gained: list[tuple[str, str]]  # (table.column, login) that couldn't read it last run
    lost: list[tuple[str, str]]
    previous_at: datetime | None

    @property
    def logins(self) -> list[str]:
        return sorted({r.name for c in self.columns for r in c.readers})


def access_report(session: Session, source: DataSource) -> AccessReport:
    """The latest snapshot, and who gained or lost access since the one before. Nothing is
    read from the customer's database here."""
    snaps = list(
        session.scalars(
            select(AccessSnapshot)
            .where(AccessSnapshot.data_source_id == source.id)
            .order_by(AccessSnapshot.taken_at.desc())
            .limit(2)
        )
    )
    if not snaps:
        return AccessReport(source.name, None, [], "no run has checked access yet", [], [], None)
    latest = snaps[0]
    columns = [ColumnAccess.from_json(d) for d in latest.columns]
    gained: list[tuple[str, str]] = []
    lost: list[tuple[str, str]] = []
    previous_at = None
    if len(snaps) > 1 and not snaps[1].skipped and not latest.skipped:
        previous_at = snaps[1].taken_at
        before = {f"{d['table']}.{d['column']}": {r["name"] for r in d["readers"]}
                  for d in snaps[1].columns}  # fmt: skip
        for c in columns:
            key = f"{c.table}.{c.column}"
            now_readers = {r.name for r in c.readers}
            if key in before:
                gained += [(key, n) for n in sorted(now_readers - before[key])]
                lost += [(key, n) for n in sorted(before[key] - now_readers)]
    return AccessReport(source.name, latest.taken_at, columns, latest.skipped, gained, lost,
                        previous_at)  # fmt: skip
