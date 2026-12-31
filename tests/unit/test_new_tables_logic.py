"""New tables without a database: what counts as the wrong type (and what must not), normal
from the dates in the data and its traps, and which starter rules are suggested."""

import re
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy.dialects import mssql, mysql, oracle, postgresql

from lumida.context.welcome import ideas_for
from lumida.detection.column_types import (
    NUMBER_PATTERNS,
    TEXT_PATTERNS,
    Verdict,
    describe,
    judge_by_name,
    judge_number,
    judge_text,
    worth_reading,
)
from lumida.detection.early import (
    DatedHistory,
    early_empty,
    early_stale,
    early_volume,
    happened_column,
)
from lumida.detection.settings import DEFAULT_DETECTION_SETTINGS as S
from lumida.discovery.catalog import Catalog, ColumnInfo, TableInfo
from lumida.graph.models import AssetProfile, DataSource, SourceKind, TypeFamily
from lumida.ingestion.base import KeyRef
from lumida.ingestion.sql.by_date import rows_per_day_query
from lumida.rules.spec import CompareConstant, NotNull, RuleSpec
from lumida.rules.spec import describe as rule_text

PG = SourceKind.POSTGRES


def _column(name: str, family: TypeFamily = TypeFamily.STRING, **kw: Any) -> ColumnInfo:
    defaults: dict[str, Any] = {"row_count": 100, "null_count": 0, "distinct_count": 50}
    return ColumnInfo(uuid.uuid4(), name, family, "varchar(40)", **{**defaults, **kw})


def _table(ref: str, *columns: ColumnInfo, **kw: Any) -> TableInfo:
    schema, name = ref.split(".")
    return TableInfo(uuid.uuid4(), schema, name, {c.name: c for c in columns},
                     kw.pop("primary_key", ()), (), (), (), estimated_rows=100, **kw)  # fmt: skip


def _judge(
    values: list[str], name: str = "x", kind: SourceKind = PG, *, is_key: bool = False
) -> Verdict | None:
    """What the database would count, counted with Python's regular expressions."""
    hits = {k: sum(1 for v in values if re.search(p, v)) for k, p in TEXT_PATTERNS.items()}
    column = _column(name, distinct_count=len(set(values)))
    return judge_text(column, len(values), hits, S, is_key=is_key, kind=kind)


def _many(make: Any, n: int = 100) -> list[str]:
    return [make(i) for i in range(n)]


@pytest.mark.parametrize(
    ("values", "family"),
    [
        (_many(lambda i: f"2024-01-{i % 28 + 1:02}"), TypeFamily.DATE),
        (_many(lambda i: f"2024{i % 12 + 1:02}{i % 28 + 1:02}"), TypeFamily.DATE),
        (_many(lambda i: f"{i % 28 + 1:02}/{i % 12 + 1:02}/2024"), TypeFamily.DATE),
        (_many(lambda i: f"{i % 28 + 1}-Jan-2024"), TypeFamily.DATE),
        (_many(lambda i: f"2024-01-{i % 28 + 1:02}T{i % 24:02}:15:00.5Z"), TypeFamily.TIMESTAMP),
        (_many(lambda i: f"{i % 24:02}:{i % 60:02}"), TypeFamily.TIME),
        (_many(lambda i: str(i * 7)), TypeFamily.INTEGER),
        (_many(lambda i: f"{i}.50   "), TypeFamily.DECIMAL),  # CHAR padding
        (_many(lambda i: f"-1,{i:03}.25"), TypeFamily.DECIMAL),
        (_many(lambda i: f"€{i}.10"), TypeFamily.DECIMAL),
        (_many(lambda i: "YN"[i % 2]), TypeFamily.BOOLEAN),
        (_many(lambda i: ["true", "false"][i % 2]), TypeFamily.BOOLEAN),
        (_many(lambda i: str(uuid.uuid5(uuid.NAMESPACE_DNS, str(i)))), TypeFamily.UUID),
        (_many(lambda i: f'{{"n": {i}}}'), TypeFamily.JSON),
    ],
)
def test_text_that_is_really_something_else(values: list[str], family: TypeFamily) -> None:
    found = _judge(values)
    assert found is not None
    assert found.family is family
    assert not found.broken


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("phone", _many(lambda i: str(5550000000 + i))),
        ("postal_code", _many(lambda i: str(10000 + i))),
        ("ref_no", _many(lambda i: str(i))),
        ("store", _many(lambda i: f"{i:04}")),  # leading zeros would be lost
        ("country", _many(lambda i: ["NO", "SE", "DK"][i % 3])),  # "no" is Norway
        ("size", _many(lambda i: str(36 + i % 6))),  # a handful of codes
        ("app_version", _many(lambda i: f"4.{i % 12 + 1}.{i % 30 + 10}")),
        ("note", _many(lambda i: f"call back on 2024-01-{i % 28 + 1:02}")),
        ("item_code", _many(lambda i: str(20241300 + i))),  # no month 13
        ("status", _many(lambda i: ["paid", "open"][i % 2])),
    ],
)
def test_text_that_is_text_on_purpose(name: str, values: list[str]) -> None:
    assert _judge(values, name) is None


def test_keys_and_databases_without_the_type_are_left_alone() -> None:
    assert _judge(_many(lambda i: str(i + 100)), is_key=True) is None
    flags = _many(lambda i: "YN"[i % 2])
    assert _judge(flags, kind=SourceKind.MYSQL) is None  # MySQL has no yes/no type
    assert _judge(["2024-01-01"] * 5) is None  # too few values


def test_values_that_cannot_be_read_and_mixed_ways_of_writing() -> None:
    good = _many(lambda i: f"2024-01-{i % 28 + 1:02}")
    bad = _judge([*good, "2024-02-31", "soon", "", ""])
    assert bad is not None
    assert (bad.unreadable, bad.blank, bad.filled, bad.broken) == (2, 2, 102, True)
    title, text = describe("shop.orders", _column("due"), bad, PG)
    assert title == "Dates in shop.orders.due are stored as text, and 2 of 102 can't be read"
    assert "Suggested type: date" in text
    assert "soon" not in text  # never a value

    clash = _judge([*_many(lambda i: f"{i % 12 + 13}/01/2024"),
                    *_many(lambda i: f"01/{i % 12 + 13}/2024")])  # fmt: skip
    assert clash is not None
    assert clash.mixed
    assert "two different days" in describe("a.b", _column("c"), clash, PG)[1]
    order_only = _judge(_many(lambda i: f"{i % 28 + 1:02}/{i % 12 + 1:02}/2024"))
    assert order_only is not None
    assert not order_only.mixed  # all day first: one way of writing


def test_dates_kept_as_numbers() -> None:
    def judge(name: str, values: list[int]) -> TypeFamily | None:
        column = _column(name, TypeFamily.INTEGER, max_repr=str(max(values)))
        if not worth_reading(column):
            return None
        hits = {
            k: sum(1 for v in values if re.search(p, str(v))) for k, p in NUMBER_PATTERNS.items()
        }
        found = judge_number(column, len(values), hits, S)
        return found.family if found else None

    assert judge("order_day", [20240101 + i % 28 for i in range(50)]) is TypeFamily.DATE
    assert judge("created_at", [1_706_000_000 + i for i in range(50)]) is TypeFamily.TIMESTAMP
    assert judge("updated_ts", [1_706_000_000_000 + i for i in range(50)]) is TypeFamily.TIMESTAMP
    assert judge("phone", [1_706_000_000 + i for i in range(50)]) is None
    assert judge("amount", [20_000_000 + 997 * i for i in range(50)]) is None
    assert judge("quantity", list(range(50))) is None


def test_flags_and_money_are_judged_by_name() -> None:
    flag = _column("is_active", TypeFamily.INTEGER, min_repr="0", max_repr="1", distinct_count=2)
    found = judge_by_name(flag, PG, S)
    assert found is not None
    assert found.family is TypeFamily.BOOLEAN
    assert judge_by_name(flag, SourceKind.MYSQL, S) is None
    count = _column("retries", TypeFamily.INTEGER, min_repr="0", max_repr="1")
    assert judge_by_name(count, PG, S) is None

    price = judge_by_name(_column("unit_price", TypeFamily.FLOAT), PG, S)
    assert price is not None
    assert price.broken
    assert judge_by_name(_column("tax_rate", TypeFamily.FLOAT), PG, S) is None
    assert judge_by_name(_column("unit_price", TypeFamily.DECIMAL), PG, S) is None


# --- normal from the dates in the data ---------------------------------------------------------

LAST = date(2026, 6, 10)  # a Wednesday


def _history(rows: dict[int, int], empty: dict[int, int] | None = None) -> DatedHistory:
    """Keys are days before LAST."""
    return DatedHistory(
        "created_at", LAST, LAST - timedelta(days=59),
        {LAST - timedelta(days=d): n for d, n in rows.items() if n},
        {"c": {LAST - timedelta(days=d): n for d, n in (empty or {}).items()}},
    )  # fmt: skip


NONE_CLOSED: frozenset[int] = frozenset()


def test_history_survives_storage() -> None:
    history = _history({0: 5, 3: 7}, {3: 2})
    stored = AssetProfile(properties={"by_date": history.to_json()})
    assert DatedHistory.of(stored) == history
    assert DatedHistory.of(AssetProfile(properties={})) is None


def test_early_volume_compares_with_the_same_weekday() -> None:
    steady = dict.fromkeys(range(30), 100)
    fine = early_volume(_history(steady), NONE_CLOSED, S)
    assert fine is not None
    assert not fine.low
    low = early_volume(_history({**steady, 0: 20}), NONE_CLOSED, S)
    assert low is not None
    assert low.low
    # 55% of the usual would count with real history; an estimate needs a bigger drop.
    cautious = early_volume(_history({**steady, 0: 55}), NONE_CLOSED, S)
    assert cautious is not None
    assert not cautious.low
    quiet_wednesdays = {d: 10 if d % 7 == 0 else 100 for d in range(30)}
    wednesday = early_volume(_history(quiet_wednesdays), NONE_CLOSED, S)
    assert wednesday is not None
    assert not wednesday.low


def test_early_volume_says_nothing_without_enough_to_go_on() -> None:
    assert early_volume(_history(dict.fromkeys(range(10), 100)), NONE_CLOSED, S) is None
    assert early_volume(_history(dict.fromkeys(range(30), 2)), NONE_CLOSED, S) is None
    assert early_volume(_history({0: 5000}), NONE_CLOSED, S) is None  # one big import
    assert early_volume(_history({}), NONE_CLOSED, S) is None


def test_early_stale_allows_one_late_day_and_closed_days() -> None:
    def missing(days: int) -> bool | None:
        found = early_stale(_history(dict.fromkeys(range(days, 40), 50)), NONE_CLOSED, S)
        return found.stale if found else None

    assert missing(0) is False
    assert missing(1) is False  # the load may simply run a day later
    assert missing(2) is True
    # Open Monday to Friday, scanned on Monday morning: the empty weekend is normal.
    sunday = DatedHistory(
        "created_at", date(2026, 6, 7), date(2026, 4, 9),
        {d: 50 for i in range(40) if (d := date(2026, 6, 5) - timedelta(days=i)).weekday() < 5},
    )  # fmt: skip
    weekend = early_stale(sunday, NONE_CLOSED, S)
    assert weekend is not None
    assert not weekend.stale


def test_early_empty_values_need_a_second_scan_and_a_step() -> None:
    rows = dict.fromkeys(range(30), 100)
    before = _history(rows, dict.fromkeys(range(30), 2))
    jumped = _history(rows, {**dict.fromkeys(range(30), 2), 0: 60, 1: 55})
    assert early_empty(None, jumped, "c", S) is None  # first scan: can't tell
    found = early_empty(before, jumped, "c", S)
    assert found is not None
    assert found.since == LAST - timedelta(days=1)
    assert (found.empty_rows, found.rows) == (115, 200)

    calm = early_empty(before, before, "c", S)
    assert calm is not None
    assert calm.since is None


def test_columns_filled_in_later_are_never_an_early_problem() -> None:
    rows = dict.fromkeys(range(30), 100)
    slope = {0: 100, 1: 95, 2: 70, 3: 40, 4: 15}  # a delivery company, filled in over days
    # Seen being filled in between two scans:
    assert early_empty(_history(rows, {**slope, 3: 70}), _history(rows, slope), "c", S) is None
    # Not seen (a quiet Sunday between the scans), but it's a slope, not a step:
    same = early_empty(_history(rows, slope), _history(rows, slope), "c", S)
    assert same is None or same.since is None


def test_which_column_says_when_a_row_happened() -> None:
    def pick(*names: str) -> str | None:
        columns = [_column(n, TypeFamily.TIMESTAMP) for n in names]
        found = happened_column(_table("a.b", *columns))
        return found.name if found else None

    assert pick("updated_at", "order_date", "created_at") == "created_at"
    assert pick("CRT_DT", "last_order_date") == "CRT_DT"
    assert pick("updated_at", "due_date", "birth_date", "loaded_at", "delivered_at") is None


@pytest.mark.parametrize("dialect", [postgresql, mysql, mssql, oracle])
def test_rows_per_day_compiles_everywhere(dialect: Any) -> None:
    query = rows_per_day_query(
        KeyRef("shop", "orders", ("note",)), "created_at", LAST, "Europe/Paris",
        dialect.dialect.name,
    )  # fmt: skip
    sql = str(query.compile(dialect=dialect.dialect()))
    assert "GROUP BY" in sql
    assert ("timezone(" in sql) is (dialect is postgresql)
    assert ("trunc(" in sql) is (dialect is oracle)


# --- starter rules -----------------------------------------------------------------------------


def test_starter_rules_come_from_names_and_from_approved_rules() -> None:
    items = _table("shop.order_items", _column("quantity", TypeFamily.INTEGER),
                   _column("sku", is_nullable=True))  # fmt: skip
    returns = _table(
        "shop.returns",
        _column("quantity", TypeFamily.INTEGER),
        _column("unit_price", TypeFamily.DECIMAL),
        _column("balance_amount", TypeFamily.DECIMAL),  # may go below zero
        _column("SKU", is_nullable=True),
        _column("created_at", TypeFamily.TIMESTAMP),
        _column("updated_at", TypeFamily.TIMESTAMP),
        _column("closed_date", TypeFamily.DATE),  # a date and a moment don't compare
        _column("trial_start", TypeFamily.DATE),
        _column("contract_end", TypeFamily.DATE),  # not a pair with trial_start
    )
    catalog = Catalog(DataSource(name="s"), {t.ref: t for t in (items, returns)})
    active: list[RuleSpec] = [
        CompareConstant(table="shop.order_items", column="quantity", op=">", value=0),
        NotNull(table="shop.order_items", column="sku"),
    ]
    assert [rule_text(spec) for spec, _ in ideas_for(returns, catalog, active)] == [
        "shop.returns.quantity > 0",
        "shop.returns.SKU is always filled",
        "shop.returns.updated_at >= created_at",
        "shop.returns.unit_price >= 0",
    ]
