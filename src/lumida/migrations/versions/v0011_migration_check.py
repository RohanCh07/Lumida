"""Migration checks: did every row arrive unchanged in the new database?

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "migration_check",
        sa.Column("id", UUID, nullable=False),
        sa.Column("tenant_id", UUID, nullable=False),
        sa.Column("pair_id", UUID, nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("requested_by", sa.String(320), nullable=False),
        sa.Column("settings", postgresql.JSONB, nullable=False),
        sa.Column("tables", postgresql.JSONB, nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_migration_check")),
        sa.ForeignKeyConstraint(["pair_id"], ["reconciliation_pair.id"], ondelete="CASCADE",
                                name=op.f("fk_migration_check_pair_id_reconciliation_pair")),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"],
                                name=op.f("fk_migration_check_tenant_id_tenant")),
    )  # fmt: skip
    op.create_index("ix_migration_check_pair_started", "migration_check",
                    ["pair_id", "started_at"])  # fmt: skip


def downgrade() -> None:
    op.drop_index("ix_migration_check_pair_started", table_name="migration_check")
    op.drop_table("migration_check")
