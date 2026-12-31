"""Welcoming a new table: starter rules for people to approve, and its questions first.

A new table has no history to compare with, but it can be checked against what *should* be
true. So for a table that appeared recently (or every table of a database added recently)
Lumida suggests a few rules, without AI:

- **borrowed**: a rule people already approved for a column of the same name elsewhere
  ("quantity is above 0" in one table, so probably in the new one too);
- **order of dates**: created before updated, start before end;
- **amounts that aren't negative** (prices, quantities, counts).

Each is tried on the data first and dropped if more than a few rows break it. What's left is
stored as ``proposed``: nothing runs until a person approves it, and a rejected suggestion
never comes back. ``context.questions`` puts a few questions about new tables first.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from lumida.discovery.catalog import Catalog, ColumnInfo, TableInfo, load_catalog
from lumida.discovery.naming import KEY_WORDS, MEASURE_WORDS, tokens
from lumida.graph.models import (
    Asset,
    DataSource,
    IngestionRun,
    Origin,
    RuleStatus,
    RunStatus,
    TypeFamily,
)
from lumida.ingestion.scan import AdapterFactory, open_adapter
from lumida.rules.spec import (
    AllowedValues,
    CompareColumns,
    CompareConstant,
    NotNull,
    RuleSpec,
    Unique,
    describe,
    signature,
    subject,
    validate,
)
from lumida.rules.store import rule_spec, rules_of, save_rule

NEW_FOR_DAYS = 14  # a table (or a whole database) counts as new for this long
MIN_ROWS = 20  # fewer rows give too little evidence
MAX_RULES_PER_TABLE = 5
MAX_WAITING = 20  # stop suggesting while this many of our suggestions wait for review
MAX_BROKEN_SHARE = 0.05  # more rows than this break it already: it isn't a rule here
SUGGESTED_BY = "lumida"

_NUMBERS = (TypeFamily.INTEGER, TypeFamily.DECIMAL, TypeFamily.FLOAT)
_TIMES = (TypeFamily.TIMESTAMP, TypeFamily.DATE)
_AMOUNT_WORDS = (MEASURE_WORDS - {"min", "max", "avg", "average", "balance"}) | {
    "cost", "fee", "weight", "stock", "duration", "salary", "distance",
}  # fmt: skip
# Amounts that can rightly go below zero.
_SIGNED_WORDS = frozenset(
    {"balance", "change", "delta", "diff", "difference", "adjustment", "discount", "refund",
     "net", "profit", "margin", "growth", "temperature", "score", "variance", "credit"}
)  # fmt: skip
# (earlier, later): the words that name each side of a pair of dates in one row.
_DATE_ORDER: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (frozenset({"created"}), frozenset({"updated", "modified", "closed", "completed", "deleted",
                                        "shipped", "delivered", "paid", "cancelled", "resolved"})),
    (frozenset({"start", "started"}), frozenset({"end", "ended", "finished", "completed"})),
    (frozenset({"shipped"}), frozenset({"delivered"})),
    (frozenset({"from"}), frozenset({"to", "until"})),
)  # fmt: skip


def first_scan_at(session: Session, source: DataSource) -> datetime | None:
    return session.scalar(
        select(func.min(IngestionRun.started_at)).where(
            IngestionRun.data_source_id == source.id,
            IngestionRun.status.in_((RunStatus.SUCCEEDED, RunStatus.PARTIAL)),
        )
    )


def new_tables(session: Session, source: DataSource, now: datetime) -> dict[uuid.UUID, datetime]:
    """Tables that appeared after the first scan, in the last ``NEW_FOR_DAYS`` days."""
    first = first_scan_at(session, source)
    if first is None:
        return {}
    found = session.execute(
        select(Asset.asset_key, Asset.first_seen_at).where(
            Asset.data_source_id == source.id,
            Asset.deleted_at.is_(None),
            Asset.first_seen_at > first,
            Asset.first_seen_at >= now - timedelta(days=NEW_FOR_DAYS),
        )
    ).tuples()
    return dict(found.all())


@dataclass
class WelcomeResult:
    new: list[str] = field(default_factory=list)  # tables that appeared recently
    rules: list[str] = field(default_factory=list)  # suggested now
    broken: int = 0  # ideas the data already contradicts
    errors: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        shown = ", ".join(self.new[:5]) + (", ..." if len(self.new) > 5 else "")
        text = f"{len(self.new)} new tables ({shown})" if self.new else "no new tables"
        text += f"; {len(self.rules)} rules suggested for review"
        return text + (f", {len(self.errors)} could not be tried" if self.errors else "")


def welcome(
    session: Session,
    source: DataSource,
    *,
    adapter_factory: AdapterFactory = open_adapter,
    now: datetime | None = None,
) -> WelcomeResult:
    """``lumida run``'s ``welcome`` step."""
    result = WelcomeResult()
    first = first_scan_at(session, source)
    now = now or session.scalar(
        select(func.max(IngestionRun.started_at)).where(IngestionRun.data_source_id == source.id)
    )
    if first is None or now is None:
        return result
    catalog = load_catalog(session, source)
    appeared = new_tables(session, source, now)
    result.new = sorted(t.ref for t in catalog.tables.values() if t.asset_key in appeared)
    whole_database = first >= now - timedelta(days=NEW_FOR_DAYS)
    tables = [
        t
        for t in catalog.tables.values()
        if t.kind == "table"
        and (t.estimated_rows or 0) >= MIN_ROWS
        and (whole_database or t.asset_key in appeared)
    ]
    # New arrivals first, then the biggest tables.
    tables.sort(key=lambda t: (t.asset_key not in appeared, -(t.estimated_rows or 0), t.ref))
    known = rules_of(session, source)
    ours = [r for r in known if r.origin is Origin.SYSTEM]
    room = MAX_WAITING - sum(1 for r in ours if r.status is RuleStatus.PROPOSED)
    per_table: dict[uuid.UUID | None, int] = {}
    for r in ours:
        per_table[r.asset_key] = per_table.get(r.asset_key, 0) + 1
    seen = {str(r.definition.get("signature")) for r in known}
    judged = {(subject(s), s.kind) for s in (rule_spec(r) for r in known)}
    active = [rule_spec(r) for r in known if r.status is RuleStatus.ACTIVE]
    todo: list[tuple[TableInfo, RuleSpec, str]] = []
    for table in tables:
        ideas = [
            (spec, why)
            for spec, why in ideas_for(table, catalog, active)
            if signature(spec) not in seen
            and (spec.kind == "compare_columns" or (subject(spec), spec.kind) not in judged)
        ]
        todo += [(table, spec, why) for spec, why in ideas]
    if not todo or room <= 0:
        return result
    with adapter_factory(source) as adapter:
        for table, spec, why in todo:
            if len(result.rules) >= room:
                break
            if per_table.get(table.asset_key, 0) >= MAX_RULES_PER_TABLE:
                continue
            try:
                tried = adapter.check_rule(spec, table.primary_key, table.estimated_rows, 0)
            except DBAPIError as exc:
                result.errors[describe(spec)] = str(exc.orig or exc).splitlines()[0][:300]
                continue
            if tried.checked_rows < MIN_ROWS:
                continue
            if tried.violating_rows > MAX_BROKEN_SHARE * tried.checked_rows:
                result.broken += 1
                continue
            evidence: dict[str, Any] = {
                "rationale": f"{why} Tried on {tried.checked_rows:,} rows: "
                + (f"{tried.violating_rows:,} break it." if tried.violating_rows else "all fit."),
                "tried": {"checked": tried.checked_rows, "breaking": tried.violating_rows},
            }
            save_rule(
                session, source=source, catalog=catalog, spec=spec, origin=Origin.SYSTEM,
                status=RuleStatus.PROPOSED, created_by=SUGGESTED_BY, now=now, evidence=evidence,
            )  # fmt: skip
            per_table[table.asset_key] = per_table.get(table.asset_key, 0) + 1
            result.rules.append(describe(spec))
    return result


def ideas_for(
    table: TableInfo, catalog: Catalog, active: list[RuleSpec]
) -> list[tuple[RuleSpec, str]]:
    """Rules that might hold for ``table``, best first, each with the reason. Pure."""
    ideas = _borrowed(table, catalog, active)
    taken = {(subject(spec)[1], spec.kind) for spec, _ in ideas}
    ideas += _date_order(table)
    ideas += [i for i in _not_negative(table) if (subject(i[0])[1], i[0].kind) not in taken]
    return ideas


def _borrowed(
    table: TableInfo, catalog: Catalog, active: list[RuleSpec]
) -> list[tuple[RuleSpec, str]]:
    out: list[tuple[RuleSpec, str]] = []
    seen: set[str] = set()
    enforced = {k[0] for k in table.declared_keys() if len(k) == 1}
    for spec in active:
        if not isinstance(spec, CompareConstant | NotNull | Unique | AllowedValues):
            continue
        other = catalog.tables.get(spec.table)
        like = other.columns.get(spec.column) if other else None
        if like is None or spec.table == table.ref:
            continue
        for column in table.columns.values():
            if tokens(column.name) != tokens(like.name) or not _same_kind(column, like):
                continue
            if isinstance(spec, NotNull) and not column.is_nullable:
                continue
            if isinstance(spec, Unique) and column.name in enforced:
                continue
            copy = spec.model_copy(update={"table": table.ref, "column": column.name})
            if signature(copy) in seen or validate(copy, catalog):
                continue
            seen.add(signature(copy))
            out.append((copy, f"You approved the same rule for {spec.table}.{spec.column}."))
    return out


def _same_kind(a: ColumnInfo, b: ColumnInfo) -> bool:
    return a.family is b.family or (a.family in _NUMBERS and b.family in _NUMBERS)


def _date_order(table: TableInfo) -> list[tuple[RuleSpec, str]]:
    times = [(set(tokens(c.name)), c) for c in table.columns.values() if c.family in _TIMES]
    out: list[tuple[RuleSpec, str]] = []
    for first_words, later_words in _DATE_ORDER:
        for words, first in times:
            for other_words, later in times:
                # A date and a moment on the same day compare wrongly, so same type only.
                if first is later or first.family is not later.family:
                    continue
                if words & first_words and other_words & later_words:
                    if words - first_words != other_words - later_words:
                        continue  # trial_start and contract_end aren't a pair
                    spec = CompareColumns(
                        table=table.ref, column=later.name, op=">=", other_column=first.name
                    )
                    out.append((spec, f"By their names, {later.name} comes after {first.name}."))
    return out


def _not_negative(table: TableInfo) -> list[tuple[RuleSpec, str]]:
    out: list[tuple[RuleSpec, str]] = []
    for c in table.columns.values():
        words = set(tokens(c.name))
        if c.family not in _NUMBERS or not words & _AMOUNT_WORDS or words & _SIGNED_WORDS:
            continue
        if words & KEY_WORDS:
            continue
        spec = CompareConstant(table=table.ref, column=c.name, op=">=", value=0)
        out.append((spec, f"{c.name} looks like an amount, and amounts are rarely negative."))
    return out
