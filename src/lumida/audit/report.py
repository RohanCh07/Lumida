"""The Database Health Audit: one report of everything Lumida knows about a database.

Built only from the metadata store (what the last runs measured), so it costs the
customer's database nothing; ``lumida audit NAME --run`` does a fresh run first. Like
every other output it holds names and numbers, never row values: it can be emailed to a
manager or attached to a proposal.

``build_audit`` gathers the facts into plain data; ``render.py`` turns them into a
self-contained HTML page (prints well to PDF) or Markdown.
"""

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lumida import __version__
from lumida.alerting.router import SEVERITY_RANK
from lumida.changes.timeline import Change, recent_changes
from lumida.detection.recording import latest_run_id
from lumida.discovery.catalog import Catalog, load_catalog
from lumida.discovery.store import current_relationships
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    Asset,
    AssetColumn,
    ColumnProfile,
    DataSource,
    Finding,
    FindingCategory,
    FindingStatus,
    HealthScope,
    HealthSnapshot,
    Incident,
    IncidentStatus,
    IngestionRun,
    RelationshipKind,
    RelationshipStatus,
    RuleStatus,
    Severity,
)
from lumida.plain import plain_words
from lumida.rules.store import rules_of

TOP_PROBLEMS = 30
TOP_TABLES = 10
TOP_RELATIONSHIPS = 40
TOP_NO_KEY = 40
CHANGE_DAYS = 7.0
SEVERITY_RANK_BY_NAME = {s.value: rank for s, rank in SEVERITY_RANK.items()}
MINOR = (Severity.LOW, Severity.INFO)

CATEGORY_WORDS = {
    FindingCategory.STRUCTURAL: "Structure",
    FindingCategory.RELATIONAL: "Links between tables",
    FindingCategory.COLUMN_VALUE: "Column values",
    FindingCategory.BUSINESS_RULE: "Business rules",
    FindingCategory.TIME_SERIES: "Volume and freshness",
    FindingCategory.ROW_OUTLIER: "Unusual rows",
    FindingCategory.CROSS_SYSTEM: "Copies that disagree",
    FindingCategory.SEMANTIC: "Personal data",
    FindingCategory.DB_HEALTH: "Database health",
}


@dataclass(frozen=True)
class Problem:
    severity: str
    category: str
    title: str
    description: str
    table: str | None
    first_seen: datetime
    status: str
    means: str = ""  # what this kind of problem is, in plain words


@dataclass(frozen=True)
class TableScore:
    table: str
    score: float
    problems: int


@dataclass(frozen=True)
class Link:
    child: str  # schema.table(cols)
    parent: str
    kind: str  # declared / found
    status: str
    confidence: float | None


@dataclass(frozen=True)
class PersonalData:
    column: str  # schema.table.column
    kinds: dict[str, float]  # kind -> share of values


@dataclass(frozen=True)
class IncidentLine:
    number: int
    title: str
    severity: str
    owner: str | None
    problems: int


@dataclass
class AuditReport:
    source: str
    kind: str
    generated_at: datetime
    version: str = __version__
    last_run_at: datetime | None = None
    last_run_status: str | None = None
    runs: int = 0
    first_run_at: datetime | None = None
    tables: int = 0
    views: int = 0
    columns: int = 0
    schemas: list[str] = field(default_factory=list)
    health: float | None = None
    previous_health: float | None = None
    schema_health: dict[str, float] = field(default_factory=dict)
    worst_tables: list[TableScore] = field(default_factory=list)
    by_severity: dict[str, int] = field(default_factory=dict)
    by_category: dict[str, int] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)  # most severe first
    problems_total: int = 0
    # Low and info problems are counted by check, not listed (unindexed columns, ...),
    # unless nothing worse is open.
    minor_by_check: dict[str, int] = field(default_factory=dict)
    declared_links: int = 0
    found_links: list[Link] = field(default_factory=list)
    found_links_total: int = 0
    no_primary_key: list[str] = field(default_factory=list)
    no_primary_key_total: int = 0
    personal_data: list[PersonalData] = field(default_factory=list)
    personal_data_unexpected: int = 0  # PII findings: personal data where names don't say so
    incidents: list[IncidentLine] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    changes_more: int = 0
    active_rules: int = 0
    proposed_rules: int = 0
    confirmed: int = 0  # findings people confirmed as real (ever)
    rejected: int = 0  # ... and rejected as not a problem

    @property
    def takeaways(self) -> list[str]:
        """The few sentences a busy reader needs, most important first."""
        out = []
        if self.health is not None:
            trend = ""
            if self.previous_health is not None and round(self.health - self.previous_health, 1):
                trend = f" ({self.health - self.previous_health:+.1f} since the run before)"
            out.append(f"Overall health is {self.health:.0f} out of 100{trend}.")
        urgent = self.by_severity.get("critical", 0) + self.by_severity.get("high", 0)
        if urgent:
            out.append(f"{urgent} problem{'s' if urgent != 1 else ''} rated high or critical "
                       "need attention first.")  # fmt: skip
        if self.found_links_total:
            out.append(
                f"Lumida found {self.found_links_total} "
                f"link{'s' if self.found_links_total != 1 else ''} between tables that the "
                f"database doesn't declare (it declares {self.declared_links}). "
                "Nothing stops those from breaking, so that's where lost records hide."
            )
        if self.no_primary_key_total:
            have = "tables have" if self.no_primary_key_total != 1 else "table has"
            out.append(f"{self.no_primary_key_total} {have} "
                       "no unique ID (primary key), so a record can be saved twice.")  # fmt: skip
        if self.personal_data_unexpected:
            out.append(f"Personal data turned up in {self.personal_data_unexpected} "
                       f"column{'s' if self.personal_data_unexpected != 1 else ''} whose name "
                       "doesn't say so.")  # fmt: skip
        if self.worst_tables and self.worst_tables[0].score < 100:
            w = self.worst_tables[0]
            out.append(f"The table that needs the most care is {w.table} (health {w.score:.0f}).")
        if not out:
            out.append("No problems found in the data Lumida has measured so far.")
        return out


def build_audit(session: Session, source: DataSource, now: datetime) -> AuditReport:
    report = AuditReport(source=source.name, kind=source.kind.value, generated_at=now)
    _runs(session, source, report)
    catalog = load_catalog(session, source)
    for t in catalog.tables.values():
        if t.kind == "table":
            report.tables += 1
        else:
            report.views += 1
        report.columns += len(t.columns)
    report.schemas = sorted({t.schema_name for t in catalog.tables.values()})
    no_key = sorted(
        t.ref for t in catalog.tables.values() if t.kind == "table" and not t.primary_key
    )
    report.no_primary_key_total = len(no_key)
    report.no_primary_key = no_key[:TOP_NO_KEY]

    _health(session, source, report)
    _problems(session, source, report)
    _links(session, catalog, report)
    _personal_data(session, source, report)
    _incidents(session, source, report)
    changes = recent_changes(session, source, report.last_run_at or now, CHANGE_DAYS)
    report.changes, report.changes_more = changes.changes, changes.more
    rules = rules_of(session, source)
    report.active_rules = sum(r.status is RuleStatus.ACTIVE for r in rules)
    report.proposed_rules = sum(r.status is RuleStatus.PROPOSED for r in rules)
    return report


def _runs(session: Session, source: DataSource, report: AuditReport) -> None:
    query = select(IngestionRun).where(IngestionRun.data_source_id == source.id)
    latest = session.scalars(query.order_by(IngestionRun.started_at.desc()).limit(1)).first()
    if latest is not None:
        report.last_run_at, report.last_run_status = latest.started_at, latest.status.value
    report.runs = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    report.first_run_at = session.scalar(
        select(func.min(IngestionRun.started_at)).where(IngestionRun.data_source_id == source.id)
    )


def _health(session: Session, source: DataSource, report: AuditReport) -> None:
    latest = session.scalars(
        select(HealthSnapshot)
        .where(HealthSnapshot.data_source_id == source.id,
               HealthSnapshot.scope == HealthScope.SOURCE)
        .order_by(HealthSnapshot.computed_at.desc())
        .limit(2)
    ).all()  # fmt: skip
    if not latest:
        return
    report.health = latest[0].score
    report.previous_health = latest[1].score if len(latest) > 1 else None
    rows = session.execute(
        select(HealthSnapshot, Asset.schema_name, Asset.name)
        .outerjoin(Asset, Asset.asset_key == HealthSnapshot.asset_key)
        .where(
            HealthSnapshot.data_source_id == source.id,
            HealthSnapshot.computed_at == latest[0].computed_at,
            HealthSnapshot.scope != HealthScope.SOURCE,
        )
    ).all()
    tables = []
    for snap, schema, name in rows:
        if snap.scope is HealthScope.SCHEMA:
            report.schema_health[snap.schema_name or ""] = snap.score
        elif name is not None:
            problems = sum(int(v) for v in snap.open_findings.values())
            tables.append(TableScore(f"{schema}.{name}", snap.score, problems))
    tables.sort(key=lambda t: (t.score, -t.problems, t.table))
    report.worst_tables = [t for t in tables if t.score < 100][:TOP_TABLES]
    report.schema_health = dict(sorted(report.schema_health.items()))


def _problems(session: Session, source: DataSource, report: AuditReport) -> None:
    active = session.execute(
        select(Finding, Asset.schema_name, Asset.name)
        .outerjoin(Asset, Asset.asset_key == Finding.asset_key)
        .where(Finding.data_source_id == source.id, Finding.status.in_(ACTIVE_FINDING_STATUSES))
    ).all()
    report.problems_total = len(active)
    counts = Counter(f.severity.value for f, _, _ in active)
    report.by_severity = dict(sorted(counts.items(), key=lambda kv: SEVERITY_RANK_BY_NAME[kv[0]]))
    report.by_category = dict(
        Counter(
            CATEGORY_WORDS.get(f.category, f.category.value) for f, _, _ in active
        ).most_common()
    )
    ordered = sorted(active, key=lambda r: (SEVERITY_RANK[r[0].severity], r[0].check_name,
                                            r[0].title))  # fmt: skip
    serious = [r for r in ordered if r[0].severity not in MINOR]
    if serious:
        minor = Counter(
            r[0].check_name.replace("_", " ") for r in ordered if r[0].severity in MINOR
        )
        report.minor_by_check = dict(minor.most_common())
        ordered = serious
    report.problems = [
        Problem(
            severity=f.severity.value,
            category=CATEGORY_WORDS.get(f.category, f.category.value),
            title=f.title,
            description=f.description,
            table=f"{schema}.{name}" if name else None,
            first_seen=f.first_detected_at,
            status=f.status.value,
            means=words.means if (words := plain_words(f.check_name)) else "",
        )
        for f, schema, name in ordered[:TOP_PROBLEMS]
    ]
    reviewed = Counter(
        session.scalars(
            select(Finding.status).where(
                Finding.data_source_id == source.id,
                Finding.status.in_([FindingStatus.CONFIRMED, FindingStatus.REJECTED]),
            )
        )
    )
    report.confirmed = reviewed[FindingStatus.CONFIRMED]
    report.rejected = reviewed[FindingStatus.REJECTED]


def _links(session: Session, catalog: Catalog, report: AuditReport) -> None:
    names = {t.asset_key: t.ref for t in catalog.tables.values()}
    columns: dict[uuid.UUID, str] = {
        c.column_key: c.name for t in catalog.tables.values() for c in t.columns.values()
    }
    found = []
    for rel in current_relationships(session, catalog):
        if rel.status is RelationshipStatus.REJECTED:
            continue
        if rel.kind is RelationshipKind.DECLARED:
            report.declared_links += 1
            continue
        child_cols = ", ".join(columns.get(p.from_column_key, "?") for p in rel.columns)
        parent_cols = ", ".join(columns.get(p.to_column_key, "?") for p in rel.columns)
        found.append(Link(
            child=f"{names.get(rel.from_asset_key, '?')}({child_cols})",
            parent=f"{names.get(rel.to_asset_key, '?')}({parent_cols})",
            kind="found", status=rel.status.value, confidence=rel.confidence,
        ))  # fmt: skip
    found.sort(key=lambda link: (-(link.confidence or 0), link.child))
    report.found_links_total = len(found)
    report.found_links = found[:TOP_RELATIONSHIPS]


def _personal_data(session: Session, source: DataSource, report: AuditReport) -> None:
    run_id = latest_run_id(session, source)
    if run_id is not None:
        rows = session.execute(
            select(Asset.schema_name, Asset.name, AssetColumn.name, ColumnProfile.extra)
            .join(AssetColumn, AssetColumn.column_key == ColumnProfile.column_key)
            .join(Asset, Asset.asset_key == AssetColumn.asset_key)
            .where(
                Asset.data_source_id == source.id,
                ColumnProfile.ingestion_run_id == run_id,
                ColumnProfile.extra.has_key("pii"),
                AssetColumn.deleted_at.is_(None),
            )
            .order_by(Asset.schema_name, Asset.name, AssetColumn.name)
        ).all()
        report.personal_data = [
            PersonalData(f"{schema}.{table}.{column}", dict(extra["pii"]))
            for schema, table, column, extra in rows
            if extra.get("pii")
        ]
    report.personal_data_unexpected = (
        session.scalar(
            select(func.count())
            .select_from(Finding)
            .where(
                Finding.data_source_id == source.id,
                Finding.category == FindingCategory.SEMANTIC,
                Finding.status.in_(ACTIVE_FINDING_STATUSES),
            )
        )
        or 0
    )


def _incidents(session: Session, source: DataSource, report: AuditReport) -> None:
    rows = session.execute(
        select(Incident, func.count(Finding.id))
        .outerjoin(Finding, Finding.incident_id == Incident.id)
        .where(Incident.data_source_id == source.id, Incident.status == IncidentStatus.OPEN)
        .group_by(Incident.id)
        .order_by(Incident.number.desc())
    ).all()
    report.incidents = [
        IncidentLine(i.number, i.title, i.severity.value, i.owner, n) for i, n in rows
    ]
    report.incidents.sort(key=lambda i: (SEVERITY_RANK_BY_NAME[i.severity], -i.number))
