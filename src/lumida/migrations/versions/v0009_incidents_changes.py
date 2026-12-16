"""Incidents (related problems with an owner and a ticket) and recorded changes (deploys,
ETL changes) that may explain a problem.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-16
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
ENUM = sa.String(length=32)


def _owned(table: str) -> list[Any]:
    return [
        sa.Column("tenant_id", UUID, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_source.id"],
            name=op.f(f"fk_{table}_data_source_id_data_source"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenant.id"], name=op.f(f"fk_{table}_tenant_id_tenant")
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "incident",
        sa.Column("id", UUID, nullable=False),
        sa.Column("data_source_id", UUID, nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("status", ENUM, nullable=False),
        sa.Column("severity", ENUM, nullable=False),
        sa.Column("owner", sa.String(320), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("created_by", sa.String(320), nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("resolved_at", TS, nullable=True),
        sa.Column("ticket_url", sa.String(1000), nullable=True),
        sa.Column("ticket_key", sa.String(200), nullable=True),
        sa.Column("history", postgresql.JSONB, nullable=False),
        *_owned("incident"),
        sa.UniqueConstraint("tenant_id", "number", name="uq_incident_tenant_number"),
    )
    op.create_index("ix_incident_source_status", "incident", ["data_source_id", "status"])

    op.create_table(
        "change_event",
        sa.Column("id", UUID, nullable=False),
        sa.Column("data_source_id", UUID, nullable=False),
        sa.Column("at", TS, nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("details", postgresql.JSONB, nullable=False),
        sa.Column("recorded_at", TS, nullable=False),
        sa.Column("recorded_by", sa.String(320), nullable=False),
        *_owned("change_event"),
    )
    op.create_index("ix_change_event_source_at", "change_event", ["data_source_id", "at"])

    op.add_column("finding", sa.Column("incident_id", UUID, nullable=True))
    op.create_foreign_key(
        op.f("fk_finding_incident_id_incident"),
        "finding",
        "incident",
        ["incident_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_finding_incident", "finding", ["incident_id"])


def downgrade() -> None:
    op.drop_index("ix_finding_incident", table_name="finding")
    op.drop_constraint(op.f("fk_finding_incident_id_incident"), "finding", type_="foreignkey")
    op.drop_column("finding", "incident_id")
    op.drop_index("ix_change_event_source_at", table_name="change_event")
    op.drop_table("change_event")
    op.drop_index("ix_incident_source_status", table_name="incident")
    op.drop_table("incident")
