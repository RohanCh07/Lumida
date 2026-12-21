"""Incidents and recorded changes (0.5).

- ``Incident``: related problems grouped into one thing to fix, with an owner and, if the
  team wants one, a ticket in GitHub or Jira. Findings point at it (``finding.incident_id``).
  ``number`` is the short, per-tenant name people use ("incident 12").
- ``ChangeEvent``: something that happened *outside* Lumida's own scans and may explain a
  problem: a deploy, an ETL change, a migration. Sent by a team's CI or typed by a person;
  shown next to the schema changes and row-count jumps Lumida measures itself.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from lumida.graph.models.base import Base, StrEnumType, TenantScoped, utcnow
from lumida.graph.models.enums import IncidentStatus, Severity


class Incident(TenantScoped, Base):
    __tablename__ = "incident"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("data_source.id"))
    number: Mapped[int]
    title: Mapped[str] = mapped_column(String(500))
    status: Mapped[IncidentStatus] = mapped_column(
        StrEnumType(IncidentStatus), default=IncidentStatus.OPEN
    )
    severity: Mapped[Severity] = mapped_column(StrEnumType(Severity))  # worst active problem
    owner: Mapped[str | None] = mapped_column(String(320))  # an email; None = nobody yet
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str] = mapped_column(String(320))  # "lumida" when grouped by a run
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    resolved_at: Mapped[datetime | None]
    ticket_url: Mapped[str | None] = mapped_column(String(1000))
    ticket_key: Mapped[str | None] = mapped_column(String(200))  # "SHOP-12", "acme/app#45"
    # Every change, oldest first: [{"at", "by", "action", "note"}].
    history: Mapped[list[dict[str, Any]]] = mapped_column(default=list)

    __table_args__ = (
        UniqueConstraint("tenant_id", "number", name="uq_incident_tenant_number"),
        Index("ix_incident_source_status", "data_source_id", "status"),
    )


class ChangeEvent(TenantScoped, Base):
    __tablename__ = "change_event"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("data_source.id"))
    at: Mapped[datetime]  # when it happened (may be earlier than when it was recorded)
    kind: Mapped[str] = mapped_column(String(32))  # deploy, etl, migration, config, other
    title: Mapped[str] = mapped_column(String(500))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)  # e.g. {"version": "2.3"}
    recorded_at: Mapped[datetime] = mapped_column(default=utcnow)
    recorded_by: Mapped[str] = mapped_column(String(320))

    __table_args__ = (Index("ix_change_event_source_at", "data_source_id", "at"),)


class AccessSnapshot(TenantScoped, Base):
    """Who could read each column holding personal data, as of one run (0.6). Kept per run
    so the report can say who *gained* access since the last one, like schema versions.

    ``columns``: ``[{"table", "column", "kinds": [...], "readers": [{"name", "via"}],
    "everyone": bool}]``; names only. ``skipped`` = why grants couldn't be read."""

    __tablename__ = "access_snapshot"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("data_source.id"))
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_run.id"))
    taken_at: Mapped[datetime]
    columns: Mapped[list[dict[str, Any]]] = mapped_column(default=list)
    skipped: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (Index("ix_access_snapshot_source_taken", "data_source_id", "taken_at"),)
