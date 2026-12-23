"""Recording a change Lumida can't see by itself: a deploy, an ETL change, a migration.

A team's CI posts one after each deploy (``POST /api/v1/sources/{name}/changes`` with an
API key), or a person adds one (``lumida change add``). Only what they send is stored:
a kind, a short title, when, and a few plain details such as a version or a commit.
"""

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from lumida.changes.settings import RECORDED_KINDS
from lumida.graph.models import ChangeEvent, DataSource, utcnow

MAX_TITLE = 500
MAX_DETAILS = 20  # keys
MAX_DETAIL_CHARS = 500  # per value


class ChangeError(ValueError):
    pass


def record_change(
    session: Session,
    source: DataSource,
    *,
    title: str,
    kind: str = "deploy",
    at: datetime | None = None,
    by: str,
    details: dict[str, Any] | None = None,
) -> ChangeEvent:
    title = title.strip()
    if not title:
        raise ChangeError("a change needs a title, e.g. 'deployed billing 2.3'")
    if len(title) > MAX_TITLE:
        raise ChangeError(f"a change's title is at most {MAX_TITLE} characters")
    if kind not in RECORDED_KINDS:
        raise ChangeError(f"kind must be one of {', '.join(RECORDED_KINDS)}")
    when = at or utcnow()
    if when.tzinfo is None:
        raise ChangeError("give the time with its zone, e.g. 2026-12-16T09:30:00+01:00")
    details = details or {}
    if len(details) > MAX_DETAILS:
        raise ChangeError(f"at most {MAX_DETAILS} details")
    clean = {}
    for key, value in details.items():
        if not isinstance(value, str | int | float):
            raise ChangeError(f"detail {key!r} must be text or a number")
        text = str(value)
        if len(text) > MAX_DETAIL_CHARS or len(str(key)) > 100:
            raise ChangeError(f"detail {key!r} is too long")
        clean[str(key)] = value
    event = ChangeEvent(
        tenant_id=source.tenant_id, data_source_id=source.id, at=when, kind=kind, title=title,
        details=clean, recorded_by=by,
    )  # fmt: skip
    session.add(event)
    session.flush()
    return event
