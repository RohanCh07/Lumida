"""The whole-database map and column history (0.6): what the web app's *Map* and table
pages draw. Read-only, from what earlier scans stored; nothing is measured here.

Built with a fixed number of queries per database (not one per table or link), so a map of
a few hundred tables stays quick.
"""

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    Asset,
    AssetColumn,
    AssetProfile,
    ColumnProfile,
    DataSource,
    Finding,
    HealthScope,
    HealthSnapshot,
    Relationship,
    RelationshipColumn,
    RelationshipStatus,
)

# Columns whose history is offered, in this order.
COLUMN_MEASURES = ("null_rate", "distinct_count", "mean", "avg_length", "row_count")


class TableNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class MapNode:
    table: str  # "schema.table"
    schema: str
    rows: int | None
    health: float | None
    problems: dict[str, int]  # active problems by severity
    in_source: bool = True  # False = a parent table in another database


@dataclass(frozen=True)
class MapEdge:
    id: uuid.UUID
    child: str
    child_columns: list[str]
    parent: str
    parent_columns: list[str]
    kind: str  # declared | inferred
    status: str
    confidence: float | None


@dataclass
class DatabaseMap:
    nodes: list[MapNode] = field(default_factory=list)
    edges: list[MapEdge] = field(default_factory=list)


@dataclass(frozen=True)
class ColumnPoint:
    at: datetime
    row_count: int | None
    null_rate: float | None
    distinct_count: int | None
    mean: float | None
    avg_length: float | None
    min_repr: str | None
    max_repr: str | None


def _ref(asset: Asset) -> str:
    return f"{asset.schema_name}.{asset.name}"


def _latest_table_scores(session: Session, source: DataSource) -> dict[uuid.UUID, float]:
    latest = session.scalar(
        select(func.max(HealthSnapshot.computed_at)).where(
            HealthSnapshot.data_source_id == source.id
        )
    )
    if latest is None:
        return {}
    rows = session.execute(
        select(HealthSnapshot.asset_key, HealthSnapshot.score).where(
            HealthSnapshot.data_source_id == source.id,
            HealthSnapshot.computed_at == latest,
            HealthSnapshot.scope == HealthScope.ASSET,
        )
    ).all()
    return {key: score for key, score in rows if key is not None}


def _latest_rows(session: Session, assets: list[Asset]) -> dict[uuid.UUID, int | None]:
    if not assets:
        return {}
    newest = (
        select(AssetProfile.asset_key, func.max(AssetProfile.measured_at).label("at"))
        .where(AssetProfile.asset_key.in_([a.asset_key for a in assets]))
        .group_by(AssetProfile.asset_key)
        .subquery()
    )
    rows = session.execute(
        select(AssetProfile.asset_key, AssetProfile.row_count).join(
            newest,
            (newest.c.asset_key == AssetProfile.asset_key)
            & (newest.c.at == AssetProfile.measured_at),
        )
    ).all()
    return dict(rows)


def database_map(
    session: Session, source: DataSource, *, include_rejected: bool = False
) -> DatabaseMap:
    """Every table still present, and every current link whose child table is in it."""
    assets = list(
        session.scalars(
            select(Asset).where(Asset.data_source_id == source.id, Asset.deleted_at.is_(None))
        )
    )
    by_key = {a.asset_key: a for a in assets}
    scores = _latest_table_scores(session, source)
    rows = _latest_rows(session, assets)
    problems: dict[uuid.UUID, Counter[str]] = defaultdict(Counter)
    for key, severity in session.execute(
        select(Finding.asset_key, Finding.severity).where(
            Finding.data_source_id == source.id,
            Finding.status.in_(ACTIVE_FINDING_STATUSES),
        )
    ):
        if key is not None:
            problems[key][severity.value] += 1

    where = [
        Relationship.tenant_id == source.tenant_id,
        Relationship.valid_to.is_(None),
        Relationship.from_asset_key.in_(list(by_key)),
    ]
    if not include_rejected:
        where.append(Relationship.status != RelationshipStatus.REJECTED)
    rels = list(session.scalars(select(Relationship).where(*where))) if by_key else []
    pairs: dict[uuid.UUID, list[tuple[int, str, str]]] = defaultdict(list)
    if rels:
        child = AssetColumn.__table__.alias("child")
        parent = AssetColumn.__table__.alias("parent")
        for rel_id, position, child_name, parent_name in session.execute(
            select(
                RelationshipColumn.relationship_id,
                RelationshipColumn.ordinal,
                child.c.name,
                parent.c.name,
            )
            .join(child, child.c.column_key == RelationshipColumn.from_column_key)
            .join(parent, parent.c.column_key == RelationshipColumn.to_column_key)
            .where(RelationshipColumn.relationship_id.in_([r.id for r in rels]))
        ):
            pairs[rel_id].append((position, child_name, parent_name))

    outside = {r.to_asset_key for r in rels} - set(by_key)
    others = (
        {a.asset_key: a for a in session.scalars(select(Asset).where(Asset.asset_key.in_(outside)))}
        if outside
        else {}
    )
    found = DatabaseMap()
    for a in sorted(assets, key=_ref):
        found.nodes.append(
            MapNode(table=_ref(a), schema=a.schema_name, rows=rows.get(a.asset_key),
                    health=scores.get(a.asset_key),
                    problems=dict(sorted(problems[a.asset_key].items())))
        )  # fmt: skip
    for a in sorted(others.values(), key=_ref):
        found.nodes.append(
            MapNode(table=_ref(a), schema=a.schema_name, rows=None, health=None, problems={},
                    in_source=False)
        )  # fmt: skip
    for r in rels:
        cols = sorted(pairs[r.id])
        parent_asset = by_key.get(r.to_asset_key) or others.get(r.to_asset_key)
        if parent_asset is None:
            continue
        found.edges.append(
            MapEdge(id=r.id, child=_ref(by_key[r.from_asset_key]),
                    child_columns=[c for _, c, _ in cols], parent=_ref(parent_asset),
                    parent_columns=[p for _, _, p in cols], kind=r.kind.value,
                    status=r.status.value, confidence=r.confidence)
        )  # fmt: skip
    found.edges.sort(key=lambda e: (e.child, e.child_columns, e.parent))
    return found


def find_table(session: Session, source: DataSource, table: str) -> Asset:
    """A table of this source by "schema.table" (or a unique bare name)."""
    schema, _, name = table.rpartition(".")
    where = [Asset.data_source_id == source.id, Asset.deleted_at.is_(None), Asset.name == name]
    if schema:
        where.append(Asset.schema_name == schema)
    found = list(session.scalars(select(Asset).where(*where)))
    if len(found) != 1:
        problem = "no table" if not found else "more than one table"
        raise TableNotFoundError(f"{problem} {table!r} in {source.name!r}")
    return found[0]


def column_history(
    session: Session, source: DataSource, table: str, column: str, *, days: int, now: datetime
) -> list[ColumnPoint]:
    """The column's stored measurements over the last ``days``, oldest first."""
    asset = find_table(session, source, table)
    col = session.scalar(
        select(AssetColumn).where(
            AssetColumn.asset_key == asset.asset_key, AssetColumn.name == column
        )
    )
    if col is None:
        raise TableNotFoundError(f"no column {column!r} in {table!r}")
    profiles = session.scalars(
        select(ColumnProfile)
        .where(
            ColumnProfile.column_key == col.column_key,
            ColumnProfile.measured_at >= now - timedelta(days=days),
        )
        .order_by(ColumnProfile.measured_at)
    )
    return [
        ColumnPoint(at=p.measured_at, row_count=p.row_count, null_rate=p.null_rate,
                    distinct_count=p.distinct_count, mean=p.mean, avg_length=p.avg_length,
                    min_repr=p.min_repr, max_repr=p.max_repr)
        for p in profiles
    ]  # fmt: skip


def to_mermaid(found: DatabaseMap) -> str:
    """The same map as a Mermaid flowchart (for docs and the CLI): parents point to children
    the way data flows; found links are dashed."""
    ids = {n.table: f"t{i}" for i, n in enumerate(found.nodes)}
    lines = ["flowchart LR"]
    for n in found.nodes:
        label = n.table.replace('"', "'")
        lines.append(f'    {ids[n.table]}["{label}"]')
    for e in found.edges:
        arrow = "-->" if e.kind == "declared" else "-.->"
        label = ", ".join(e.child_columns).replace('"', "'").replace("|", "/")
        lines.append(f"    {ids[e.parent]} {arrow}|{label}| {ids[e.child]}")
    return "\n".join(lines) + "\n"
