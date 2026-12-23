"""Reconciliation pairs and their migration checks (0.6), under ``/api/v1``. A check is a
job (``lumida serve`` does it), since a big table takes minutes."""

import uuid

from fastapi import APIRouter
from fastapi.responses import Response
from sqlalchemy import select

from lumida.accounts.store import audit
from lumida.api.auth import DB, Reviewer, Viewer
from lumida.api.incident_routes import REPORT_CSP
from lumida.api.onboarding_routes import JobOut, job_out
from lumida.api.schemas import (
    MigrationCheckOut,
    NewMigrationCheck,
    PairOut,
    TableCheckOut,
)
from lumida.api.views import NotFoundError
from lumida.graph.models import DataSource, JobKind, MigrationCheck, ReconciliationPair
from lumida.migration.check import as_json, check_tables, is_safe, latest_checks
from lumida.migration.render import migration_to_html
from lumida.onboarding.jobs import enqueue

router = APIRouter(prefix="/api/v1")


def _pair(session: DB, name: str, tenant_id: uuid.UUID) -> ReconciliationPair:
    pair = session.scalar(select(ReconciliationPair).where(
        ReconciliationPair.name == name, ReconciliationPair.tenant_id == tenant_id))  # fmt: skip
    if pair is None:
        raise NotFoundError(f"no reconciliation pair named {name!r}")
    return pair


def check_out(record: MigrationCheck) -> MigrationCheckOut:
    return MigrationCheckOut(
        id=record.id, started_at=record.started_at, finished_at=record.finished_at,
        status=record.status, requested_by=record.requested_by, safe=is_safe(record),
        error=record.error, tables=[TableCheckOut(**as_json(t)) for t in check_tables(record)],
    )  # fmt: skip


def _names(session: DB, pair: ReconciliationPair) -> tuple[str, str]:
    return (session.get_one(DataSource, pair.left_source_id).name,
            session.get_one(DataSource, pair.right_source_id).name)  # fmt: skip


@router.get("/pairs")
def pairs(session: DB, me: Viewer) -> list[PairOut]:
    """Every reconciliation pair (a database and its copy), with its latest migration check."""
    query = select(ReconciliationPair).where(ReconciliationPair.tenant_id == me.tenant_id)
    found = session.scalars(query.order_by(ReconciliationPair.name))
    out = []
    for p in found:
        left, right = _names(session, p)
        last = latest_checks(session, p, 1)
        out.append(PairOut(name=p.name, left=left, right=right, settings=p.settings,
                           last_check=check_out(last[0]) if last else None))  # fmt: skip
    return out


@router.get("/pairs/{name}/migration-checks")
def migration_checks(name: str, session: DB, me: Viewer) -> list[MigrationCheckOut]:
    return [check_out(c) for c in latest_checks(session, _pair(session, name, me.tenant_id))]


@router.post("/pairs/{name}/migration-checks", status_code=202)
def start_migration_check(name: str, body: NewMigrationCheck, session: DB, me: Reviewer) -> JobOut:
    """Queue a check of every row of the pair, by key. Asking again while one is waiting
    returns the waiting job."""
    pair = _pair(session, name, me.tenant_id)
    left = session.get_one(DataSource, pair.left_source_id)
    job, created = enqueue(session, tenant_id=me.tenant_id, kind=JobKind.MIGRATION_CHECK,
                           by=me.email, source=left,
                           payload={"pair_id": str(pair.id), "by": me.email,
                                    "settings": body.model_dump()})  # fmt: skip
    if created:
        audit(session, me.tenant_id, me.email, "job.request", job,
              {"kind": JobKind.MIGRATION_CHECK.value, "pair": name})  # fmt: skip
    session.commit()
    return job_out(session, job)


@router.get("/migration-checks/{check_id}/report")
def migration_report(check_id: uuid.UUID, session: DB, me: Viewer) -> Response:
    record = session.get(MigrationCheck, check_id)
    if record is None or record.tenant_id != me.tenant_id:
        raise NotFoundError(f"no migration check with id {check_id}")
    pair = session.get_one(ReconciliationPair, record.pair_id)
    left, right = _names(session, pair)
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in pair.name)
    return Response(migration_to_html(record, pair.name, left, right),
                    media_type="text/html; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="lumida-migration-{safe}.html"',
        "Content-Security-Policy": REPORT_CSP})  # fmt: skip
