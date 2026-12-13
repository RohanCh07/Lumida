"""Storing a drafted semantic layer and the human decisions about it.

Drafting again never duplicates an element (same signature), never touches one a person
already reviewed, and never proposes again what someone rejected. Proposals the new
draft no longer makes (a column became a key, a table was dropped) are withdrawn.
"""

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from lumida.context.store import load_context
from lumida.discovery.catalog import Catalog
from lumida.graph.models import (
    ColumnProfile,
    DataSource,
    Origin,
    RelationshipStatus,
    RuleStatus,
    SemanticElement,
    SemanticKind,
)
from lumida.rules.store import known_relationships
from lumida.semantic_layer.draft import (
    Draft,
    DraftElement,
    Link,
    draft_semantic_layer,
    snake,
)
from lumida.semantic_layer.settings import (
    DEFAULT_SEMANTIC_LAYER_SETTINGS,
    SemanticLayerSettings,
)

DRAFTED_BY = "lumida"

ALLOWED_TRANSITIONS: dict[RuleStatus, set[RuleStatus]] = {
    RuleStatus.PROPOSED: {RuleStatus.ACTIVE, RuleStatus.REJECTED},
    RuleStatus.ACTIVE: {RuleStatus.DISABLED},
    RuleStatus.DISABLED: {RuleStatus.ACTIVE},
    RuleStatus.REJECTED: {RuleStatus.PROPOSED},  # reconsider
}


class InvalidSemanticChangeError(ValueError):
    pass


@dataclass
class DraftResult:
    draft: Draft
    created: list[SemanticElement] = field(default_factory=list)
    refreshed: int = 0  # still-proposed elements brought up to date
    kept: int = 0  # reviewed elements left as they are
    withdrawn: int = 0  # proposals the new draft no longer makes
    joins_awaiting_review: int = 0  # relationships proposed but not confirmed yet

    def summary(self) -> str:
        counts = {k: 0 for k in SemanticKind}
        for e in self.draft.elements:
            counts[e.kind] += 1
        text = (
            f"draft: {counts[SemanticKind.ENTITY]} entities, "
            f"{counts[SemanticKind.DIMENSION]} dimensions, {counts[SemanticKind.METRIC]} metrics "
            f"in {len({e.table for e in self.draft.elements})} tables; "
            f"{len(self.created)} new, {self.refreshed} refreshed, {self.kept} already reviewed, "
            f"{self.withdrawn} withdrawn"
        )
        if self.joins_awaiting_review:
            text += (
                f"; {self.joins_awaiting_review} discovered relationships aren't used until "
                "confirmed (lumida relationships list)"
            )
        return text


def element_signature(
    kind: SemanticKind, asset_key: uuid.UUID, column_key: uuid.UUID | None, role: str
) -> str:
    text = f"{kind.value}|{asset_key}|{column_key or '-'}|{role}"
    return hashlib.sha256(text.encode()).hexdigest()


def trusted_links(
    session: Session, catalog: Catalog
) -> tuple[list[Link], frozenset[tuple[str, str]], int]:
    """Relationships a semantic layer may join through (declared or confirmed), the
    columns of the ones still waiting for a person (keys all the same), and how many wait."""
    links: list[Link] = []
    waiting: set[tuple[str, str]] = set()
    count = 0
    for link, status, _ in known_relationships(session, catalog):
        if status == RelationshipStatus.CONFIRMED.value:  # declared FKs are stored confirmed
            links.append(link)
        else:
            count += 1
            child, child_cols, parent, parent_cols = link
            waiting |= {(child, c) for c in child_cols} | {(parent, c) for c in parent_cols}
    return links, frozenset(waiting), count


def pii_columns(session: Session, catalog: Catalog) -> frozenset[tuple[str, str]]:
    """(table, column) pairs the latest personal-data check found to hold PII."""
    by_key = {
        c.column_key: (t.ref, c.name) for t in catalog.tables.values() for c in t.columns.values()
    }
    if not by_key:
        return frozenset()
    found: set[tuple[str, str]] = set()
    seen: set[uuid.UUID] = set()
    rows = session.execute(
        select(ColumnProfile.column_key, ColumnProfile.extra)
        .where(ColumnProfile.column_key.in_(list(by_key)))
        .order_by(ColumnProfile.column_key, ColumnProfile.measured_at.desc())
    )
    for column_key, extra in rows:
        if column_key in seen:
            continue  # only the latest measurement counts
        seen.add(column_key)
        if (extra or {}).get("pii"):
            found.add(by_key[column_key])
    return frozenset(found)


def draft_and_save(
    session: Session,
    source: DataSource,
    catalog: Catalog,
    *,
    now: datetime,
    settings: SemanticLayerSettings = DEFAULT_SEMANTIC_LAYER_SETTINGS,
) -> DraftResult:
    links, candidate_keys, waiting = trusted_links(session, catalog)
    draft = draft_semantic_layer(
        catalog,
        links,
        pii=pii_columns(session, catalog),
        candidate_keys=candidate_keys,
        settings=settings,
    )
    result = DraftResult(draft=draft, joins_awaiting_review=waiting)
    existing = {e.signature: e for e in elements_of(session, source)}
    wanted: set[str] = set()
    for item in draft.elements:
        table = catalog.tables[item.table]
        column_key = table.columns[item.column].column_key if item.column else None
        sig = element_signature(item.kind, table.asset_key, column_key, item.role)
        wanted.add(sig)
        current = existing.get(sig)
        if current is None:
            element = _new(source, item, table.asset_key, column_key, sig, now)
            session.add(element)
            result.created.append(element)
        elif current.status is RuleStatus.PROPOSED and current.origin is Origin.SYSTEM:
            current.name, current.definition = item.name, _definition(item)
            current.evidence = {**current.evidence, "why": item.why, "role": item.role}
            result.refreshed += 1
        else:
            result.kept += 1
    for sig, element in existing.items():
        if sig not in wanted and element.status is RuleStatus.PROPOSED:
            session.delete(element)
            result.withdrawn += 1
    session.flush()
    return result


def _definition(item: DraftElement) -> dict[str, object]:
    return {"role": item.role, **item.definition}


def _new(
    source: DataSource,
    item: DraftElement,
    asset_key: uuid.UUID,
    column_key: uuid.UUID | None,
    sig: str,
    now: datetime,
) -> SemanticElement:
    return SemanticElement(
        tenant_id=source.tenant_id,
        data_source_id=source.id,
        kind=item.kind,
        asset_key=asset_key,
        column_key=column_key,
        name=item.name,
        definition=_definition(item),
        origin=Origin.SYSTEM,
        status=RuleStatus.PROPOSED,
        confidence=None,
        evidence={"why": item.why, "role": item.role},
        signature=sig,
        created_at=now,
        created_by=DRAFTED_BY,
    )


def elements_of(
    session: Session, source: DataSource, status: RuleStatus | None = None
) -> list[SemanticElement]:
    query = (
        select(SemanticElement)
        .where(
            SemanticElement.tenant_id == source.tenant_id,
            SemanticElement.data_source_id == source.id,
        )
        .order_by(SemanticElement.created_at, SemanticElement.kind, SemanticElement.name)
    )
    if status is not None:
        query = query.where(SemanticElement.status == status)
    return list(session.scalars(query))


def find_element(session: Session, source: DataSource, id_prefix: str) -> SemanticElement:
    matches = [e for e in elements_of(session, source) if str(e.id).startswith(id_prefix)]
    if len(matches) != 1:
        raise LookupError(f"{len(matches)} semantic layer elements match id prefix {id_prefix!r}")
    return matches[0]


def review_element(
    session: Session,
    element: SemanticElement,
    to_status: RuleStatus,
    *,
    actor: str,
    now: datetime,
    note: str | None = None,
) -> None:
    if to_status not in ALLOWED_TRANSITIONS[element.status]:
        raise InvalidSemanticChangeError(
            f"an element that is {element.status.value} can't become {to_status.value}"
        )
    history = list(element.evidence.get("review_history", []))
    history.append(
        {
            "at": now.isoformat(),
            "by": actor,
            "from": element.status.value,
            "to": to_status.value,
            "note": note,
        }
    )
    element.evidence = {**element.evidence, "review_history": history}
    element.status = to_status
    element.reviewed_by, element.reviewed_at = actor, now
    session.flush()


def rename_element(
    session: Session, element: SemanticElement, name: str, *, actor: str, now: datetime
) -> None:
    """A person's better name ("revenue" instead of "total_amount")."""
    clean = snake(name)
    history = list(element.evidence.get("review_history", []))
    history.append({"at": now.isoformat(), "by": actor, "renamed": [element.name, clean]})
    element.evidence = {**element.evidence, "review_history": history}
    element.name = clean
    if element.origin is Origin.SYSTEM:
        element.origin = Origin.USER  # a person shaped it; drafting again won't overwrite
    session.flush()


Descriptions = dict[tuple[uuid.UUID | None, uuid.UUID | None], str]


def descriptions(session: Session, source: DataSource) -> Descriptions:
    """Descriptions people (or their dbt project) gave tables and columns."""
    return dict(load_context(session, source).descriptions)
