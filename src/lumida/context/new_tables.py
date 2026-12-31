"""What the web app shows about tables that appeared recently: how far learning is, and what
people can already do (answer questions, review suggested rules)."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lumida.context.questions import generate
from lumida.context.welcome import new_tables
from lumida.detection.early import DatedHistory
from lumida.detection.settings import DEFAULT_DETECTION_SETTINGS
from lumida.discovery.catalog import load_catalog
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    AssetProfile,
    DataSource,
    Finding,
    RuleStatus,
)
from lumida.graph.queries import get_asset_profile_history
from lumida.rules.store import rules_of


@dataclass(frozen=True)
class NewTable:
    table: str
    first_seen_at: datetime
    rows: int | None
    checks_done: int
    checks_needed: int
    learned_from: str | None
    open_questions: int
    suggested_rules: int
    problems: int


def describe_new_tables(session: Session, source: DataSource, now: datetime) -> list[NewTable]:
    """Newest first."""
    appeared = new_tables(session, source, now)
    if not appeared:
        return []
    catalog = load_catalog(session, source)
    questions = Counter(
        q.data.get("new_table") for q in generate(session, source, now=now, limit=10_000)
    )
    rules = Counter(r.asset_key for r in rules_of(session, source, RuleStatus.PROPOSED))
    scans = dict(
        session.execute(
            select(AssetProfile.asset_key, func.count())
            .where(AssetProfile.asset_key.in_(appeared))
            .group_by(AssetProfile.asset_key)
        )
        .tuples()
        .all()
    )
    problems = dict(
        session.execute(
            select(Finding.asset_key, func.count())
            .where(Finding.asset_key.in_(appeared), Finding.status.in_(ACTIVE_FINDING_STATUSES))
            .group_by(Finding.asset_key)
        )
        .tuples()
        .all()
    )
    out = []
    for t in catalog.tables.values():
        if t.asset_key not in appeared or t.kind != "table":
            continue
        latest = get_asset_profile_history(session, t.asset_key, limit=1)
        history = DatedHistory.of(latest[0]) if latest else None
        out.append(
            NewTable(
                table=t.ref,
                first_seen_at=appeared[t.asset_key],
                rows=t.estimated_rows,
                checks_done=scans.get(t.asset_key, 0),
                checks_needed=DEFAULT_DETECTION_SETTINGS.min_history_scans + 1,
                learned_from=history.column if history and history.rows else None,
                open_questions=questions[t.ref],
                suggested_rules=rules[t.asset_key],
                problems=problems.get(t.asset_key, 0),
            )
        )
    return sorted(out, key=lambda t: (-t.first_seen_at.timestamp(), t.table))
