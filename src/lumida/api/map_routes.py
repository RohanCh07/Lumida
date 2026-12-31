"""The whole-database map, a table's page and a column's history (0.6), under ``/api/v1``.
Read-only and viewer role: they show what earlier scans stored."""

import uuid
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lumida.api.auth import DB, Viewer
from lumida.api.onboarding_routes import JobOut, job_out
from lumida.api.schemas import (
    ByDateOut,
    ColumnHistoryOut,
    ColumnOut,
    ColumnPointOut,
    DayRowsOut,
    MapEdgeOut,
    MapNodeOut,
    MapOut,
    NewQuestion,
    NewTableOut,
    QuestionAnswerOut,
    TableOut,
)
from lumida.context.new_tables import describe_new_tables
from lumida.detection.early import DatedHistory
from lumida.discovery.catalog import load_catalog
from lumida.discovery.map import (
    MapEdge,
    MapNode,
    TableNotFoundError,
    column_history,
    database_map,
)
from lumida.graph.models import JobKind, utcnow
from lumida.graph.queries import get_asset_profile_history
from lumida.ingestion.sources import get_source
from lumida.onboarding.jobs import enqueue
from lumida.reasoning.answers import search

router = APIRouter(prefix="/api/v1")


def _node(n: MapNode) -> MapNodeOut:
    return MapNodeOut(table=n.table, schema_name=n.schema, rows=n.rows, health=n.health,
                      problems=n.problems, in_source=n.in_source)  # fmt: skip


def _edge(e: MapEdge) -> MapEdgeOut:
    return MapEdgeOut(**asdict(e))


@router.get("/sources/{name}/map")
def source_map(name: str, session: DB, me: Viewer, include_rejected: bool = False) -> MapOut:
    """Every table (rows, health, open problems) and every link between them."""
    found = database_map(session, get_source(session, name, me.tenant_id),
                         include_rejected=include_rejected)  # fmt: skip
    return MapOut(nodes=[_node(n) for n in found.nodes], edges=[_edge(e) for e in found.edges])


@router.get("/sources/{name}/tables/{table}")
def table_page(name: str, table: str, session: DB, me: Viewer) -> TableOut:
    """One table: its columns with their latest measurements, and its links."""
    src = get_source(session, name, me.tenant_id)
    found = database_map(session, src)
    node = next((n for n in found.nodes if n.table == table and n.in_source), None)
    info = load_catalog(session, src).tables.get(table)
    if node is None or info is None:
        raise TableNotFoundError(f"no table {table!r} in {src.name!r}")
    columns = [
        ColumnOut(
            name=c.name, type=c.native_type, family=c.family.value, nullable=c.is_nullable,
            in_primary_key=c.name in info.primary_key, rows=c.row_count,
            null_rate=(c.null_count / c.row_count if c.row_count and c.null_count is not None
                       else None),
            distinct=c.distinct_count, min=c.min_repr, max=c.max_repr,
        )
        for c in info.columns.values()
    ]  # fmt: skip
    return TableOut(
        table=table, kind=info.kind, rows=node.rows, health=node.health, problems=node.problems,
        primary_key=list(info.primary_key), columns=columns,
        links=[_edge(e) for e in found.edges if table in (e.child, e.parent)],
        by_date=_by_date(session, info.asset_key),
    )  # fmt: skip


def _by_date(session: Session, asset_key: uuid.UUID) -> ByDateOut | None:
    latest = get_asset_profile_history(session, asset_key, limit=1)
    history = DatedHistory.of(latest[0]) if latest else None
    if history is None or not history.rows:
        return None
    days = [DayRowsOut(day=d, rows=history.rows.get(d, 0)) for d in history.days()]
    return ByDateOut(column=history.column, days=days)


@router.get("/sources/{name}/new-tables")
def new_tables_route(name: str, session: DB, me: Viewer) -> list[NewTableOut]:
    """Tables that appeared in the last two weeks, and what Lumida can do for each already."""
    src = get_source(session, name, me.tenant_id)
    return [NewTableOut(**asdict(t)) for t in describe_new_tables(session, src, utcnow())]


@router.get("/sources/{name}/tables/{table}/columns/{column}/history")
def column_history_route(
    name: str,
    table: str,
    column: str,
    session: DB,
    me: Viewer,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> ColumnHistoryOut:
    """The column's null rate, distinct values, mean, length and extremes per scan."""
    src = get_source(session, name, me.tenant_id)
    points = column_history(session, src, table, column, days=days, now=utcnow())
    return ColumnHistoryOut(table=table, column=column, days=days,
                            points=[ColumnPointOut(**asdict(p)) for p in points])  # fmt: skip


# --- plain-English questions (0.6) ------------------------------------------------------------


class AskOut(BaseModel):
    mode: Literal["ai", "search"]
    answer: QuestionAnswerOut | None = None  # search: right away
    job: JobOut | None = None  # ai: poll /jobs/{id}; its result holds the answer


@router.post("/sources/{name}/ask")
def ask(name: str, body: NewQuestion, request: Request, session: DB, me: Viewer) -> AskOut:
    """A question in plain English, answered from what Lumida knows about the database
    (never from its data). With AI on, a job answers it in sentences; otherwise a search."""
    src = get_source(session, name, me.tenant_id)
    if body.ai and request.app.state.ai_enabled:
        job, _ = enqueue(session, tenant_id=me.tenant_id, kind=JobKind.QUESTION, by=me.email,
                         payload={"source_id": str(src.id), "question": body.question})  # fmt: skip
        session.commit()
        return AskOut(mode="ai", job=job_out(session, job))
    found = search(session, src, body.question)
    return AskOut(mode="search", answer=QuestionAnswerOut(**asdict(found)))
