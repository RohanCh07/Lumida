"""Learning what's normal from the dates already in the data.

The checks compare a table with its own earlier scans, and need about a week of them. Most
tables remember more than that: ``created_at`` says how many rows every past day got. So
while a table has too few scans, Lumida counts its rows per day (inside the database, one
query per table) and the volume, staleness and empty-value checks use those days instead.

It is an estimate, and treated as one. Rows may have been changed or deleted since, so it
takes a bigger change, the severity is lower and the finding says where "normal" came from.
Two traps get their own guard:

- **A load that always runs a day late** looks the same as one that failed, so a single
  empty day is never reported; two expected days without rows are.
- **Columns filled in later** (a delivery company, a refund reason) are always emptier for
  recent rows. A column is judged only when an earlier scan shows its empty values stay
  empty, and only for a sudden step, not a slope.

Collected by the ``history`` step of ``lumida run``, kept with the scan's measurements
(``AssetProfile.properties["by_date"]``) and read by the normal checks, which take over by
themselves once there are enough scans.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from lumida.detection.context import USABLE_RUNS, daily
from lumida.detection.settings import DEFAULT_DETECTION_SETTINGS, DetectionSettings
from lumida.detection.stats import is_volume_drop, robust_z
from lumida.discovery.catalog import ColumnInfo, TableInfo, load_catalog
from lumida.discovery.naming import tokens
from lumida.graph.models import AssetProfile, DataSource, IngestionRun, TypeFamily
from lumida.ingestion.base import KeyRef
from lumida.ingestion.scan import AdapterFactory, open_adapter
from lumida.ingestion.sources import scan_settings
from lumida.service.schedule import zone

BY_DATE = "by_date"
TIME_FAMILIES = (TypeFamily.TIMESTAMP, TypeFamily.DATE)
# Words that say when a row came to exist, best first; and words that say something else.
_HAPPENED = (
    ("created", "inserted", "registered", "crt"),
    ("ordered", "placed", "booked", "occurred", "happened", "joined", "signed", "received",
     "logged", "recorded", "submitted", "sent", "paid", "invoiced", "shipped", "sold"),
    ("date", "time", "timestamp", "at", "on", "day"),
)  # fmt: skip
_SOMETHING_ELSE = frozenset(
    {"updated", "modified", "changed", "deleted", "removed", "expire", "expired", "expiry",
     "expiration", "expected", "planned", "scheduled", "estimated", "start", "end", "from", "to",
     "until", "birth", "birthday", "dob", "last", "next", "due", "loaded", "refreshed", "synced",
     "ingested", "etl", "valid", "effective", "delivered", "delivery", "travel", "event",
     "closed", "completed", "cancelled", "canceled", "target", "deadline", "renewal"}
)  # fmt: skip


@dataclass(frozen=True)
class DatedHistory:
    """What a table's own dates say about its past."""

    column: str  # the date column the days come from
    last_day: date  # the last complete day before the scan
    since: date  # the first day counted
    rows: dict[date, int]
    empty: dict[str, dict[date, int]] = field(default_factory=dict)  # column -> day -> rows

    def to_json(self) -> dict[str, Any]:
        return {
            "column": self.column,
            "last_day": self.last_day.isoformat(),
            "since": self.since.isoformat(),
            "rows": {d.isoformat(): n for d, n in sorted(self.rows.items())},
            "empty": {
                c: {d.isoformat(): n for d, n in sorted(days.items()) if n}
                for c, days in self.empty.items()
            },
        }

    @classmethod
    def of(cls, profile: AssetProfile | None) -> "DatedHistory | None":
        data = (profile.properties or {}).get(BY_DATE) if profile is not None else None
        if not data:
            return None
        return cls(
            column=data["column"],
            last_day=date.fromisoformat(data["last_day"]),
            since=date.fromisoformat(data["since"]),
            rows={date.fromisoformat(d): int(n) for d, n in data["rows"].items()},
            empty={
                c: {date.fromisoformat(d): int(n) for d, n in days.items()}
                for c, days in data["empty"].items()
            },
        )

    def days(self, closed: frozenset[int] = frozenset()) -> list[date]:
        """Every open day from the first one with rows to the last complete one."""
        if not self.rows:
            return []
        first = min(self.rows)
        every = (first + timedelta(days=i) for i in range((self.last_day - first).days + 1))
        return [d for d in every if d.weekday() not in closed]


# --- judging (pure) -------------------------------------------------------------------------


@dataclass(frozen=True)
class EarlyVolume:
    rows: int  # on the last complete day
    usual: float
    samples: list[int]
    low: bool


@dataclass(frozen=True)
class EarlyStale:
    newest: date
    missed: int  # days that usually have rows, and had none since
    stale: bool


@dataclass(frozen=True)
class EarlyEmpty:
    since: date | None  # the first day of the jump (None = no jump)
    baseline: float
    current: float
    rows: int
    empty_rows: int
    days: int  # days "normal" was read from


def expected_weekdays(
    history: DatedHistory, closed: frozenset[int], s: DetectionSettings
) -> frozenset[int]:
    """Weekdays that usually have rows, up to the newest day with any (what came after is
    what's being judged)."""
    if not history.rows:
        return frozenset()
    newest = max(history.rows)
    seen: dict[int, list[bool]] = {}
    for day in history.days(closed):
        if day <= newest:
            seen.setdefault(day.weekday(), []).append(history.rows.get(day, 0) > 0)
    enough, usual = s.early_min_same_weekday, s.early_weekday_regularity
    return frozenset(
        w for w, had in seen.items() if len(had) >= enough and sum(had) / len(had) >= usual
    )


def _enough(history: DatedHistory, closed: frozenset[int], s: DetectionSettings) -> bool:
    if not history.rows:
        return False
    newest = max(history.rows)
    return sum(1 for d in history.days(closed) if d <= newest) >= s.early_min_days


def early_volume(
    history: DatedHistory, closed: frozenset[int], s: DetectionSettings
) -> EarlyVolume | None:
    """The last complete day against earlier ones of the same weekday. None = can't tell.
    A day without any rows is left to ``early_stale``: the load may simply run later."""
    day = history.last_day
    rows = history.rows.get(day, 0)
    if rows == 0 or not _enough(history, closed, s):
        return None
    if day.weekday() not in expected_weekdays(history, closed, s):
        return None
    samples = [
        history.rows.get(d, 0)
        for d in history.days(closed)
        if d < day and d.weekday() == day.weekday()
    ]
    if len(samples) < s.early_min_same_weekday:
        return None
    usual = median(samples)
    if usual < s.volume_min_baseline_rows:
        return None
    low = is_volume_drop(rows, usual, s.early_volume_drop_ratio, s.volume_noise_sigmas)
    return EarlyVolume(rows, usual, samples, low)


def early_stale(
    history: DatedHistory, closed: frozenset[int], s: DetectionSettings
) -> EarlyStale | None:
    """Days that usually have rows and had none, counted back from the last complete day."""
    if not _enough(history, closed, s):
        return None
    expected = expected_weekdays(history, closed, s)
    newest = max(history.rows)
    usual = [history.rows.get(d, 0) for d in history.days(closed) if d <= newest]
    if not expected or median(usual) < s.freshness_min_trickle_rows:
        return None
    missed = sum(1 for d in history.days(closed) if d > newest and d.weekday() in expected)
    return EarlyStale(newest, missed, missed >= s.early_stale_days)


def filled_in_later(before: DatedHistory, now: DatedHistory, column: str) -> bool:
    """Did rows that were empty at the earlier scan get a value since? Then recent rows are
    always emptier, and that says nothing about a problem."""
    was, is_ = before.empty.get(column, {}), now.empty.get(column, {})
    return any(
        n - is_.get(day, 0) >= max(1, 0.05 * n) for day, n in was.items() if day >= now.since
    )


def early_empty(
    before: DatedHistory | None, now: DatedHistory, column: str, s: DetectionSettings
) -> EarlyEmpty | None:
    """A sudden step in how often ``column`` is empty, by the day the rows were created.
    None = can't tell (first scan, too few days, or a column that is filled in later)."""
    if before is None or before.column != now.column or column not in now.empty:
        return None
    if column not in before.empty or filled_in_later(before, now, column):
        return None
    empty = now.empty[column]
    days = [
        (d, empty.get(d, 0), n)
        for d, n in sorted(now.rows.items())
        if n >= s.early_null_min_rows and d <= now.last_day
    ]
    if len(days) < s.early_min_days:
        return None
    normal = [e / n for d, e, n in days if (now.last_day - d).days >= s.early_null_recent_days]
    if len(normal) < s.min_history_scans:
        return None
    baseline = median(normal)

    def unusual(share: float) -> bool:
        return (
            share - baseline >= s.early_null_min_increase
            and robust_z(share, normal, s.early_null_min_spread) >= s.robust_z_threshold
        )

    run: list[tuple[date, int, int]] = []
    for d, e, n in reversed(days):
        if not unusual(e / n):
            break
        run.append((d, e, n))
    rows, empty_rows = sum(n for _, _, n in run), sum(e for _, e, _ in run)
    shares = [e / n for _, e, n in run]
    recent = bool(run) and (now.last_day - run[-1][0]).days < s.early_null_recent_days
    # A step, not a slope: filling in later shows as shares that fall day by day.
    step = bool(run) and min(shares) - baseline >= 0.5 * (max(shares) - baseline)
    if not (recent and step) or empty_rows < s.early_null_min_empty:
        d, e, n = days[-1]
        return EarlyEmpty(None, baseline, e / n, n, e, len(normal))
    return EarlyEmpty(run[-1][0], baseline, empty_rows / rows, rows, empty_rows, len(normal))


# --- collecting -----------------------------------------------------------------------------


@dataclass
class LearnResult:
    learned: dict[str, str] = field(default_factory=dict)  # table -> its date column
    no_dates: int = 0  # tables still learning, without a column that says when
    too_big: int = 0
    errors: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        if not (self.learned or self.no_dates or self.too_big or self.errors):
            return "enough scans of every table: dates in the data not needed"
        text = f"{len(self.learned)} tables read back from their own dates"
        for n, why in (
            (self.no_dates, "without a usable date"),
            (self.too_big, "too big to count"),
            (len(self.errors), "could not be read"),
        ):
            text += f", {n} {why}" if n else ""
        return text


def happened_column(table: TableInfo) -> ColumnInfo | None:
    """The column that says when a row came to exist (``created_at``, ``order_date``)."""
    ranked = []
    for c in table.columns.values():
        words = set(tokens(c.name))
        if c.family not in TIME_FAMILIES or words & _SOMETHING_ELSE or not c.row_count:
            continue
        if (c.null_count or 0) > 0.05 * c.row_count:
            continue  # empty for some rows: those would be missing from every day
        rank = next((i for i, group in enumerate(_HAPPENED) if words & set(group)), None)
        if rank is not None:
            ranked.append((rank, c.name, c))
    return min(ranked, key=lambda r: r[:2])[2] if ranked else None


def learn_from_dates(
    session: Session,
    source: DataSource,
    *,
    adapter_factory: AdapterFactory = open_adapter,
    settings: DetectionSettings = DEFAULT_DETECTION_SETTINGS,
) -> LearnResult:
    """Rows per day for every table that still has too few scans, stored with the latest
    scan. ``lumida run``'s ``history`` step."""
    result = LearnResult()
    run = session.scalar(
        select(IngestionRun)
        .where(IngestionRun.data_source_id == source.id, IngestionRun.status.in_(USABLE_RUNS))
        .order_by(IngestionRun.started_at.desc())
        .limit(1)
    )
    if run is None:
        return result
    scan = scan_settings(source)
    today = run.started_at.astimezone(zone(scan.timezone)).date()
    since = today - timedelta(days=settings.early_window_days)
    targets: list[tuple[TableInfo, ColumnInfo, AssetProfile]] = []
    for table in sorted(load_catalog(session, source).tables.values(), key=lambda t: t.ref):
        if table.kind != "table":
            continue
        profile = _still_learning(session, table, run, settings)
        if profile is None or not table.estimated_rows:
            continue
        clock = happened_column(table)
        if clock is None:
            result.no_dates += 1
        elif table.estimated_rows > scan.sample_row_threshold and not _indexed_first(table, clock):
            result.too_big += 1  # would read every row; an index makes it cheap
        else:
            targets.append((table, clock, profile))
    if not targets:
        return result
    with adapter_factory(source) as adapter:
        for table, clock, profile in targets:
            keys = set(table.primary_key) | {clock.name}
            nullable = [
                c.name
                for c in table.columns.values()
                if c.is_nullable and c.name not in keys and c.family not in TIME_FAMILIES
            ][: settings.early_null_max_columns]
            key = KeyRef(table.schema_name, table.name, tuple(nullable), table.estimated_rows)
            tz = scan.timezone if "with time zone" in clock.native_type.lower() else None
            try:
                counted = adapter.rows_per_day(key, clock.name, since, tz)
            except DBAPIError as exc:
                result.errors[table.ref] = str(exc.orig or exc).splitlines()[0][:300]
                continue
            # Today isn't over; the first day is cut off by the time zone.
            days = [d for d in counted if since < d.day < today]
            history = DatedHistory(
                clock.name,
                today - timedelta(days=1),
                since + timedelta(days=1),
                {d.day: d.rows for d in days},
                {c: {d.day: d.empty[c] for d in days if d.empty[c]} for c in nullable},
            )
            profile.properties = {**profile.properties, BY_DATE: history.to_json()}
            if days:
                result.learned[table.ref] = clock.name
            else:
                result.no_dates += 1
    session.flush()
    return result


def _still_learning(
    session: Session, table: TableInfo, run: IngestionRun, s: DetectionSettings
) -> AssetProfile | None:
    """The table's measurements from ``run``, if it has too few earlier scans to judge."""
    recent = list(
        session.scalars(
            select(AssetProfile)
            .where(
                AssetProfile.asset_key == table.asset_key,
                AssetProfile.measured_at <= run.started_at,
            )
            .order_by(AssetProfile.measured_at.desc())
            .limit(4 * (s.min_history_scans + 2))
        )
    )
    if not recent or recent[0].ingestion_run_id != run.id:
        return None
    # Volume needs one scan more than the others: it compares differences between scans.
    scans = daily(recent[::-1], s.time_series_min_gap_hours)
    return recent[0] if len(scans) < s.min_history_scans + 2 else None


def _indexed_first(table: TableInfo, column: ColumnInfo) -> bool:
    return any(list(i.get("columns", []))[:1] == [column.name] for i in table.indexes)
