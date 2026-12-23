"""Migration checks (0.6): did every row arrive unchanged? One row per check of a
reconciliation pair, with a result per table. A report, not findings: a migration is
checked a few times before cut-over, not every night."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from lumida.graph.models.base import Base, TenantScoped, utcnow


class MigrationCheck(TenantScoped, Base):
    __tablename__ = "migration_check"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    pair_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reconciliation_pair.id", ondelete="CASCADE")
    )
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(32), default="running")  # running|done|failed
    requested_by: Mapped[str] = mapped_column(String(320))
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # [{"left", "right", "key", "columns", "rows_left", "rows_right", "matched", "missing",
    #   "extra", "changed", "sample_missing", "sample_extra", "sample_changed", "note"}]
    tables: Mapped[list[dict[str, Any]]] = mapped_column(default=list)
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_migration_check_pair_started", "pair_id", "started_at"),)
