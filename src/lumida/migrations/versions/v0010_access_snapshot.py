"""Who could read each column holding personal data, per run (the access report).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "access_snapshot",
        sa.Column("id", UUID, nullable=False),
        sa.Column("tenant_id", UUID, nullable=False),
        sa.Column("data_source_id", UUID, nullable=False),
        sa.Column("ingestion_run_id", UUID, nullable=True),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("columns", postgresql.JSONB, nullable=False),
        sa.Column("skipped", sa.String(500), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_snapshot")),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_source.id"],
                                name=op.f("fk_access_snapshot_data_source_id_data_source")),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_run.id"],
                                name=op.f("fk_access_snapshot_ingestion_run_id_ingestion_run")),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"],
                                name=op.f("fk_access_snapshot_tenant_id_tenant")),
    )  # fmt: skip
    op.create_index(
        "ix_access_snapshot_source_taken", "access_snapshot", ["data_source_id", "taken_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_access_snapshot_source_taken", table_name="access_snapshot")
    op.drop_table("access_snapshot")
