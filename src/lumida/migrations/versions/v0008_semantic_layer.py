"""Semantic layer drafts: entities, dimensions and metrics a person approves.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
ENUM = sa.String(length=32)
TABLE = "semantic_element"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", UUID, nullable=False),
        sa.Column("data_source_id", UUID, nullable=False),
        sa.Column("kind", ENUM, nullable=False),
        sa.Column("asset_key", UUID, nullable=False),
        sa.Column("column_key", UUID, nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("definition", postgresql.JSONB, nullable=False),
        sa.Column("origin", ENUM, nullable=False),
        sa.Column("status", ENUM, nullable=False),
        sa.Column("confidence", sa.Double(), nullable=True),
        sa.Column("evidence", postgresql.JSONB, nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("reviewed_by", sa.String(200), nullable=True),
        sa.Column("reviewed_at", TS, nullable=True),
        sa.Column("tenant_id", UUID, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_source.id"],
            name=op.f(f"fk_{TABLE}_data_source_id_data_source"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_key"], ["asset.asset_key"], name=op.f(f"fk_{TABLE}_asset_key_asset")
        ),
        sa.ForeignKeyConstraint(
            ["column_key"],
            ["asset_column.column_key"],
            name=op.f(f"fk_{TABLE}_column_key_asset_column"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenant.id"], name=op.f(f"fk_{TABLE}_tenant_id_tenant")
        ),
        sa.CheckConstraint(
            "origin <> 'ai' OR confidence IS NOT NULL",
            name=op.f(f"ck_{TABLE}_ai_requires_confidence"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f(f"ck_{TABLE}_confidence_range"),
        ),
    )
    op.create_index(
        "ux_semantic_element_signature", TABLE, ["data_source_id", "signature"], unique=True
    )
    op.create_index(
        "ix_semantic_element_source_status", TABLE, ["tenant_id", "data_source_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_semantic_element_source_status", table_name=TABLE)
    op.drop_index("ux_semantic_element_signature", table_name=TABLE)
    op.drop_table(TABLE)
