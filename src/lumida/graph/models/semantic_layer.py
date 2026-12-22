"""A drafted semantic layer: entities, dimensions and metrics, one row each.

Lumida drafts them from what it already knows (keys, confirmed relationships, column
profiles); a person approves each one, and only approved (``active``) elements are
exported. Elements point at stable table/column keys, so a renamed column keeps its
element (and the export uses the new name). ``signature`` identifies an element across
drafts, so drafting again never duplicates one, and a rejected element is never
proposed again.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from lumida.graph.models.base import Base, StrEnumType, TenantScoped, utcnow
from lumida.graph.models.enums import Origin, RuleStatus, SemanticKind


class SemanticElement(TenantScoped, Base):
    __tablename__ = "semantic_element"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("data_source.id"))
    kind: Mapped[SemanticKind] = mapped_column(StrEnumType(SemanticKind))
    asset_key: Mapped[uuid.UUID] = mapped_column(ForeignKey("asset.asset_key"))
    # NULL for elements of the whole table, e.g. a count of its rows.
    column_key: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("asset_column.column_key"))
    name: Mapped[str] = mapped_column(String(255))
    # Per kind, e.g. {"type": "foreign", "entity": "customer"}, {"type": "time",
    # "granularity": "day", "default_time": true}, {"agg": "sum", "description": "..."}.
    definition: Mapped[dict[str, Any]] = mapped_column(default=dict)
    origin: Mapped[Origin] = mapped_column(StrEnumType(Origin))
    status: Mapped[RuleStatus] = mapped_column(StrEnumType(RuleStatus))
    confidence: Mapped[float | None]
    evidence: Mapped[dict[str, Any]] = mapped_column(default=dict)
    signature: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str] = mapped_column(String(200))
    reviewed_by: Mapped[str | None] = mapped_column(String(200))
    reviewed_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("origin <> 'ai' OR confidence IS NOT NULL", name="ai_requires_confidence"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        Index("ux_semantic_element_signature", "data_source_id", "signature", unique=True),
        Index("ix_semantic_element_source_status", "tenant_id", "data_source_id", "status"),
    )
