"""New tables and databases against real databases: columns stored as the wrong type, normal
learned from the dates in the data, and starter rules and questions for a new table."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from lumida.context.new_tables import describe_new_tables
from lumida.context.questions import QUESTIONS_PER_NEW_TABLE, generate
from lumida.context.welcome import welcome
from lumida.db import create_db_engine
from lumida.detection.column_types import WRONG_TYPE, check_column_types
from lumida.detection.early import learn_from_dates
from lumida.detection.runner import detect
from lumida.discovery.discover import discover
from lumida.graph.models import DataSource, Finding, FindingStatus, Origin, RuleStatus, Severity
from lumida.ingestion.postgres import PostgresAdapter
from lumida.ingestion.scan import scan_source
from lumida.ingestion.settings import ScanSettings
from lumida.lab.runner import build_lab, lab_scan_time, tick
from lumida.rules.store import review_rule, rules_of

SETTINGS = ScanSettings(exclude_schemas=("aide_lab",))
NIGHT = datetime(2026, 6, 11, 3, tzinfo=UTC)  # a Thursday; the last complete day is the 10th


def _factory(url: str) -> Callable[[DataSource], Any]:
    return lambda _source: PostgresAdapter(url, SETTINGS)


def _run(lab: Engine, *statements: str) -> None:
    with lab.begin() as conn:
        for statement in statements:
            conn.execute(text(statement))


def _night(session: Session, source: DataSource, url: str, at: datetime) -> None:
    scan_source(session, source, observed_at=at, adapter_factory=_factory(url))
    learn_from_dates(session, source, adapter_factory=_factory(url))
    detect(session, source)


def _open(session: Session, source: DataSource, check: str) -> dict[str, Finding]:
    found = session.scalars(
        select(Finding).where(
            Finding.data_source_id == source.id,
            Finding.check_name == check,
            Finding.status == FindingStatus.OPEN,
        )
    )
    return {f.title: f for f in found}


def test_columns_stored_as_the_wrong_type(
    session: Session, source: DataSource, make_database: Callable[[], str]
) -> None:
    url = make_database()
    lab = create_db_engine(url)
    _run(
        lab,
        """CREATE TABLE bookings (
            id integer PRIMARY KEY, booked_on varchar(20), check_in integer, seen_at bigint,
            guests text, paid char(1), price double precision, is_vip integer,
            phone varchar(20), zip varchar(10), note text, extras text, created_at timestamptz)""",
        """INSERT INTO bookings SELECT i,
            CASE WHEN i % 100 = 0 THEN 'tomorrow'
                 ELSE to_char(date '2026-01-01' + i % 90, 'YYYY-MM-DD') END,
            to_char(date '2026-01-01' + i % 90, 'YYYYMMDD')::integer, 1767225600 + i * 60,
            (i % 15)::text, CASE WHEN i % 2 = 0 THEN 'Y' ELSE 'N' END, i * 1.1, i % 2,
            (5550000000 + i)::text, (10000 + i)::text, 'room ' || i, '{"beds": ' || i % 5 || '}',
            now()
            FROM generate_series(1, 400) i""",
    )
    scan_source(session, source, observed_at=NIGHT, adapter_factory=_factory(url))
    result = check_column_types(session, source, adapter_factory=_factory(url))
    assert (result.errors, result.skipped) == ({}, None)

    found = _open(session, source, WRONG_TYPE)
    better = {f.title.split(" in ")[1].split()[0]: f for f in found.values()}
    assert {ref: f.evidence["suggested_type"] for ref, f in better.items()} == {
        "public.bookings.booked_on": "date",
        "public.bookings.check_in": "date",
        "public.bookings.seen_at": "timestamptz",
        "public.bookings.guests": "bigint",
        "public.bookings.paid": "boolean",
        "public.bookings.price": "numeric",
        "public.bookings.is_vip": "boolean",
        "public.bookings.extras": "jsonb",
    }
    booked = better["public.bookings.booked_on"]
    assert booked.evidence["unreadable_values"] == 4
    assert booked.severity is Severity.MEDIUM
    assert "tomorrow" not in f"{booked.title}{booked.description}{booked.evidence}"
    assert better["public.bookings.check_in"].severity is Severity.LOW

    # Fixed by the database team: resolved by itself; the rest is refreshed, not doubled.
    _run(lab, "UPDATE bookings SET booked_on = NULL WHERE booked_on = 'tomorrow'",
         "ALTER TABLE bookings ALTER booked_on TYPE date USING booked_on::date")  # fmt: skip
    later = NIGHT + timedelta(days=1)
    scan_source(session, source, observed_at=later, adapter_factory=_factory(url))
    again = check_column_types(session, source, adapter_factory=_factory(url))
    assert (again.opened, again.refreshed, again.resolved) == (0, 7, 1)
    lab.dispose()


def test_an_old_database_is_judged_from_the_first_night(
    session: Session, source: DataSource, make_database: Callable[[], str]
) -> None:
    url = make_database()
    lab = create_db_engine(url)
    tables = ("orders", "refunds", "signups")
    _run(lab, *[
        f"CREATE TABLE {t} (id serial PRIMARY KEY, city text, created_at timestamptz NOT NULL)"
        for t in tables
    ])  # fmt: skip
    # Every table got 50 rows a day; then orders had a bad day, refunds stopped on the 7th.
    rows = """INSERT INTO {t} (city, created_at) SELECT 'Pune', d + n * interval '10 minutes'
              FROM generate_series({since}, {until}, interval '1 day') d,
                   generate_series(1, {n}) n"""
    since = "timestamptz '2026-04-20 00:00Z'"
    for t, until, n in (("orders", "09", 50), ("refunds", "07", 50), ("signups", "10", 50)):
        _run(lab, rows.format(t=t, since=since, until=f"timestamptz '2026-06-{until} 00:00Z'", n=n))
    day = "timestamptz '2026-06-10 00:00Z'"
    _run(lab, rows.format(t="orders", since=day, until=day, n=8))
    _night(session, source, url, NIGHT)

    (volume,) = _open(session, source, "volume_drop").values()
    assert volume.title == "public.orders got 8 new rows on 2026-06-10; usually about 50"
    assert volume.severity is Severity.MEDIUM
    assert volume.evidence["early_estimate"] is True
    (stale,) = _open(session, source, "stale_table").values()
    assert stale.title == "public.refunds got nothing new since 2026-06-07"
    assert not _open(session, source, "null_rate_spike")  # the first scan can't tell

    # Next night: orders and refunds are back, and the sign-up form stopped saving the city.
    day = "timestamptz '2026-06-11 00:00Z'"
    for t in tables:
        _run(lab, rows.format(t=t, since=day, until=day, n=50))
    _run(lab, "UPDATE signups SET city = NULL WHERE created_at >= '2026-06-11 00:00Z'")
    _night(session, source, url, NIGHT + timedelta(days=1))
    assert not _open(session, source, "volume_drop")
    assert not _open(session, source, "stale_table")
    (empty,) = _open(session, source, "null_rate_spike").values()
    assert empty.evidence["since"] == "2026-06-11"
    assert "public.signups.city jumped from 0.0% to 100.0%" in empty.title
    lab.dispose()


def test_the_clean_lab_stays_quiet_from_day_one(
    session: Session, source: DataSource, make_database: Callable[[], str]
) -> None:
    url = make_database()
    lab = create_db_engine(url)
    state = build_lab(lab, seed=41, size="small")

    def night(day: Any) -> None:
        _night(session, source, url, lab_scan_time(day))
        check_column_types(session, source, adapter_factory=_factory(url))

    night(state.current_day)
    learned = learn_from_dates(session, source, adapter_factory=_factory(url))
    assert "shop.orders" in learned.learned
    assert learned.errors == {}
    tick(lab, 9, on_day_end=night)  # through the hand-over to real history
    lab.dispose()
    for check in ("volume_drop", "stale_table", "null_rate_spike", WRONG_TYPE):
        assert not _open(session, source, check), check
    assert not learn_from_dates(session, source, adapter_factory=_factory(url)).learned


def test_a_new_table_gets_questions_first_and_suggested_rules(
    session: Session, source: DataSource, make_database: Callable[[], str]
) -> None:
    url = make_database()
    lab = create_db_engine(url)
    state = build_lab(lab, seed=42, size="tiny")
    first = lab_scan_time(state.current_day)
    scan_source(session, source, observed_at=first, adapter_factory=_factory(url))
    discover(session, source, adapter_factory=_factory(url))

    # A database added today: starter rules, all tried on the data, none running yet.
    started = welcome(session, source, adapter_factory=_factory(url))
    assert started.new == []
    assert "shop.order_items.quantity >= 0" in started.rules
    assert "shop.shipments.delivered_at >= shipped_at" in started.rules
    assert started.errors == {}
    suggested = rules_of(session, source)
    assert {(r.origin, r.status) for r in suggested} == {(Origin.SYSTEM, RuleStatus.PROPOSED)}
    quantity = next(r for r in suggested if r.name == "shop.order_items.quantity >= 0")
    review_rule(session, quantity, RuleStatus.ACTIVE, actor="maria", now=first)
    for r in suggested:
        if r is not quantity:
            review_rule(session, r, RuleStatus.REJECTED, actor="maria", now=first)

    _run(
        lab,
        """CREATE TABLE shop.returns (id integer PRIMARY KEY, rma text, quantity integer,
            reason text, created_at timestamptz, updated_at timestamptz)""",
        """INSERT INTO shop.returns SELECT i, 'R' || i, 1 + i % 3,
            CASE WHEN i % 2 = 0 THEN 'broken' ELSE 'too small' END, now(), now()
            FROM generate_series(1, 60) i""",
    )
    later = first + timedelta(days=1)
    scan_source(session, source, observed_at=later, adapter_factory=_factory(url))
    met = welcome(session, source, adapter_factory=_factory(url))
    lab.dispose()
    assert met.new == ["shop.returns"]
    assert sorted(met.rules) == [
        "shop.returns.quantity >= 0",
        "shop.returns.updated_at >= created_at",
    ]  # fmt: skip  (rejected ones for other tables don't come back)
    by_name = {r.name: r for r in rules_of(session, source)}
    why = by_name["shop.returns.quantity >= 0"].evidence["rationale"]
    assert "You approved the same rule for shop.order_items.quantity" in why

    asked = generate(session, source, now=later, limit=10)
    assert [q.data.get("new_table") for q in asked[:QUESTIONS_PER_NEW_TABLE]] == (
        ["shop.returns"] * QUESTIONS_PER_NEW_TABLE
    )
    assert len({q.kind for q in asked[:QUESTIONS_PER_NEW_TABLE]}) == QUESTIONS_PER_NEW_TABLE
    assert all("new_table" not in q.data for q in asked[QUESTIONS_PER_NEW_TABLE:])
    assert len({q.key for q in asked}) == len(asked)

    (shown,) = describe_new_tables(session, source, later)
    assert (shown.table, shown.rows, shown.checks_done) == ("shop.returns", 60, 1)
    assert (shown.open_questions, shown.suggested_rules) == (QUESTIONS_PER_NEW_TABLE, 2)
