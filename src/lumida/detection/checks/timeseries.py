"""Time-series checks on table-level history: volume and freshness."""

import math
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from statistics import median
from typing import Any

from lumida.detection.context import DetectionContext, fingerprint
from lumida.detection.early import DatedHistory, early_stale, early_volume
from lumida.detection.framework import Check, CheckOutput, Observation
from lumida.detection.stats import is_volume_drop, volume_noise
from lumida.discovery.catalog import TableInfo
from lumida.graph.models import AssetProfile, FindingCategory, TypeFamily
from lumida.reconcile.compare import comparable

VOLUME_DROP = "volume_drop"
STALE_TABLE = "stale_table"
FRESHNESS_DEADLINE = "freshness_deadline"

TIME_FAMILIES = (TypeFamily.TIMESTAMP, TypeFamily.DATE)


@dataclass(frozen=True)
class _Clock:
    """The timestamp column that best shows when a table was last filled."""

    regularity: float  # share of earlier scans in which it moved forward
    name: str
    column_key: uuid.UUID
    previous: str  # its maximum at the previous scan
    latest: str  # its maximum now
    batch: bool  # filled by a scheduled load (see loads_in_batches), not trickling in


def volume_drop(ctx: DetectionContext) -> CheckOutput:
    """Rows added since the previous scan far below the usual, compared with the same
    weekday when there is enough history (weekends are naturally quieter)."""
    s, out = ctx.settings, CheckOutput()
    for table in ctx.catalog.tables.values():
        history, current = ctx.asset_series(table.asset_key)
        if current is None or ctx.is_closed_day(current.measured_at):
            continue  # nothing to judge, or a day the business is closed (no data expected)
        series = [*history, current]
        if any(p.row_count is None or p.row_count_is_estimate for p in series):
            continue
        deltas = _deltas(series)  # (profile, rows added since the previous scan)
        if len(deltas) < 2:
            out.learning += 1
            _early_volume_drop(ctx, table, current, out)
            continue
        *past, (_, added) = deltas
        if not ctx.enough_history(past):
            out.learning += 1
            _early_volume_drop(ctx, table, current, out)
            continue
        if any(d < 0 for _, d in past):
            continue  # tables that shrink (full refreshes, purges) aren't append-like
        past = [(p, d) for p, d in past if not ctx.is_closed_day(p.measured_at)]
        if not past:
            continue
        baseline_values, basis = volume_baseline(
            [(p.measured_at.weekday(), d) for p, d in past],
            current.measured_at.weekday(),
            s.min_same_weekday_samples,
        )
        usual = median(baseline_values)
        fp = fingerprint(VOLUME_DROP, table.asset_key)
        if usual < s.volume_min_baseline_rows:
            continue
        out.evaluated.add(fp)
        if not is_volume_drop(added, usual, s.volume_drop_ratio, s.volume_noise_sigmas):
            continue
        noise = volume_noise(usual)
        out.observations.append(
            Observation(
                fingerprint=fp,
                category=FindingCategory.TIME_SERIES,
                severity=s.severity_volume_drop,
                title=f"{table.ref} got {added:,} new rows; usually about {usual:,.0f}",
                description=(
                    f"Since the previous scan {table.ref} gained {added:,} rows, "
                    f"{added / usual:.0%} of the usual {usual:,.0f} "
                    f"(median of {len(baseline_values)} scans on {basis}). "
                    f"The drop of {usual - added:,.0f} rows is "
                    f"{(usual - added) / noise:.1f}x the normal day-to-day noise for this "
                    f"table (about ±{noise:,.1f} rows). A load may have failed or been partial."
                ),
                evidence={
                    "rows_added": added,
                    "usual_rows_added": usual,
                    "ratio": round(added / usual, 3),
                    "threshold_ratio": s.volume_drop_ratio,
                    "noise_rows": round(noise, 2),
                    "drop_in_noise_units": round((usual - added) / noise, 2),
                    "threshold_noise_units": s.volume_noise_sigmas,
                    "baseline": basis,
                    "baseline_samples": baseline_values,
                },
                asset_key=table.asset_key,
            )
        )
    return out


def stale_table(ctx: DetectionContext) -> CheckOutput:
    """A table whose timestamp/date column advanced on (almost) every earlier scan didn't
    advance this time: the job that fills it probably didn't run."""
    s, out = ctx.settings, CheckOutput()
    for table in ctx.catalog.tables.values():
        _, this_scan = ctx.asset_series(table.asset_key)
        if this_scan is not None and ctx.is_closed_day(this_scan.measured_at):
            continue  # nothing new is expected on a closed day
        best: _Clock | None = None
        enough = moved = False
        for column in table.columns.values():
            if column.family not in TIME_FAMILIES:
                continue
            history, current = ctx.column_series(column.column_key)
            if current is None or current.max_repr is None:
                continue
            values = [p.max_repr for p in history if p.max_repr is not None]
            if not ctx.enough_history(values):
                continue
            enough = True
            moved = moved or current.max_repr > values[-1]
            advanced = sum(1 for a, b in pairwise(values) if b > a)
            regularity = advanced / (len(values) - 1)
            if regularity < s.freshness_min_regularity:
                continue
            if best is None or regularity > best.regularity:
                best = _Clock(
                    regularity,
                    column.name,
                    column.column_key,
                    values[-1],
                    current.max_repr,
                    loads_in_batches(values, s.freshness_batch_tolerance_minutes),
                )
        if not enough:
            out.learning += 1
            _early_stale_table(ctx, table, this_scan, out)
            continue
        fp = fingerprint(STALE_TABLE, table.asset_key)
        if moved:
            out.evaluated.add(fp)  # something new arrived, so an earlier finding is over
        if best is None:
            continue  # no column that normally moves: freshness can't be judged
        trickle = not best.batch
        if trickle and _usual_rows_added(ctx, table.asset_key) < s.freshness_min_trickle_rows:
            continue  # rows trickle in a few a day: a quiet day is chance, not a stuck job
        out.evaluated.add(fp)
        if best.latest > best.previous:
            continue
        name, latest = best.name, best.latest
        out.observations.append(
            Observation(
                fingerprint=fp,
                category=FindingCategory.TIME_SERIES,
                severity=s.severity_stale,
                title=f"{table.ref} got nothing new: the latest {name} is still {latest}",
                description=(
                    f"{table.ref}.{name} moved forward in {best.regularity:.0%} of the previous "
                    "scans, "
                    f"but not since the last one (still {latest}). The process that fills "
                    f"{table.ref} probably didn't run."
                ),
                evidence={
                    "column": name,
                    "latest_value": latest,
                    "previous_value": best.previous,
                    "regularity": round(best.regularity, 3),
                    "threshold_regularity": s.freshness_min_regularity,
                },
                asset_key=table.asset_key,
                column_key=best.column_key,
            )
        )
    return out


def _early_volume_drop(
    ctx: DetectionContext, table: TableInfo, current: AssetProfile, out: CheckOutput
) -> None:
    """Too few scans yet: judge the last complete day by the table's own dates (early.py)."""
    s, history = ctx.settings, DatedHistory.of(current)
    if history is None:
        return
    found = early_volume(history, ctx.people.closed_weekdays, s)
    if found is None:
        return
    fp = fingerprint(VOLUME_DROP, table.asset_key)
    out.evaluated.add(fp)
    if not found.low:
        return
    out.observations.append(
        Observation(
            fingerprint=fp,
            category=FindingCategory.TIME_SERIES,
            severity=s.severity_early,
            title=(
                f"{table.ref} got {found.rows:,} new rows on {history.last_day}; "
                f"usually about {found.usual:,.0f}"
            ),
            description=(
                f"{found.rows:,} rows in {table.ref} have {history.column} on "
                f"{history.last_day}, {found.rows / found.usual:.0%} of the usual "
                f"{found.usual:,.0f} (median of {len(found.samples)} earlier days, same "
                f"weekday). {_early_note(history)} A load may have failed or been partial."
            ),
            evidence={
                "rows_added": found.rows,
                "usual_rows_added": found.usual,
                "ratio": round(found.rows / found.usual, 3),
                "threshold_ratio": s.early_volume_drop_ratio,
                "baseline_samples": found.samples,
                **_early_evidence(history),
            },
            asset_key=table.asset_key,
        )
    )


def _early_stale_table(
    ctx: DetectionContext, table: TableInfo, current: AssetProfile | None, out: CheckOutput
) -> None:
    s, history = ctx.settings, DatedHistory.of(current)
    if history is None:
        return
    found = early_stale(history, ctx.people.closed_weekdays, s)
    if found is None:
        return
    fp = fingerprint(STALE_TABLE, table.asset_key)
    out.evaluated.add(fp)
    if not found.stale:
        return
    out.observations.append(
        Observation(
            fingerprint=fp,
            category=FindingCategory.TIME_SERIES,
            severity=s.severity_early,
            title=f"{table.ref} got nothing new since {found.newest}",
            description=(
                f"The newest {table.ref}.{history.column} is on {found.newest}. Since then "
                f"{found.missed} days passed that usually have new rows. "
                f"{_early_note(history)} The process that fills {table.ref} probably stopped."
            ),
            evidence={
                "column": history.column,
                "latest_value": found.newest.isoformat(),
                "days_missed": found.missed,
                "threshold_days_missed": s.early_stale_days,
                **_early_evidence(history),
            },
            asset_key=table.asset_key,
            column_key=table.columns[history.column].column_key
            if history.column in table.columns
            else None,
        )
    )


def _early_note(history: DatedHistory) -> str:
    return (
        "Lumida hasn't watched this table long enough yet, so “usual” is an early estimate "
        f"from the dates in {history.column}."
    )


def _early_evidence(history: DatedHistory) -> dict[str, Any]:
    return {
        "early_estimate": True,
        "learned_from_column": history.column,
        "learned_from_days": len(history.days()),
    }


_TIME_OF_DAY = re.compile(r"[ T](\d{2}):(\d{2})")
_MINUTES_PER_DAY = 24 * 60


def loads_in_batches(maxima: list[str], tolerance_minutes: float) -> bool:
    """Does a clock column look filled by one scheduled load per scan? Yes if it holds
    plain dates, or if its newest value lands at about the same time of day every scan
    (a nightly job stamping 02:00). Rows created by users all day long make the newest
    value land at a different time each day (17:00, then 09:00): that's trickle."""
    minutes = []
    for value in maxima:
        match = _TIME_OF_DAY.search(value)
        if match is None:
            return True  # a date, or an unreadable value: judge it as before
        minutes.append(int(match[1]) * 60 + int(match[2]))
    if len(minutes) < 2:
        return True
    # Spread of times of day, also measured across midnight (23:50 and 00:10 are close).
    shifted = [(m + _MINUTES_PER_DAY // 2) % _MINUTES_PER_DAY for m in minutes]
    spread = min(max(m) - min(m) for m in (minutes, shifted))
    return spread <= 2 * tolerance_minutes


def _usual_rows_added(ctx: DetectionContext, asset_key: uuid.UUID) -> float:
    """Median rows gained per earlier scan; infinite when that isn't known exactly, so the
    table is still judged (better a question than a silent miss)."""
    history, _ = ctx.asset_series(asset_key)
    if any(p.row_count is None or p.row_count_is_estimate for p in history):
        return math.inf
    deltas = [added for _, added in _deltas(history)]
    return median(deltas) if deltas else math.inf


def volume_baseline(
    past: list[tuple[int, int]], weekday: int, min_same_weekday: int
) -> tuple[list[int], str]:
    """Earlier row increases to compare with: those on the same weekday if there are
    enough (weekly seasonality), otherwise all of them. ``past`` is (weekday, rows added)."""
    same_day = [added for day, added in past if day == weekday]
    if len(same_day) >= min_same_weekday:
        return same_day, "the same weekday"
    return [added for _, added in past], "recent scans"


def _deltas(series: list[AssetProfile]) -> list[tuple[AssetProfile, int]]:
    return [(cur, (cur.row_count or 0) - (prev.row_count or 0)) for prev, cur in pairwise(series)]


def freshness_deadline(ctx: DetectionContext) -> CheckOutput:
    """A table people gave a deadline (``lumida ask`` / ``context set --deadline``) went
    longer than that without new rows. Works from the first scan: no history needed.
    Closed weekdays between the newest row and the scan don't count against it."""
    s, out = ctx.settings, CheckOutput()
    for asset_key, (column_name, max_hours) in ctx.people.freshness.items():
        table = next((t for t in ctx.catalog.tables.values() if t.asset_key == asset_key), None)
        column = table.columns.get(column_name) if table else None
        if table is None or column is None:
            continue
        _, current = ctx.column_series(column.column_key)
        newest = _moment(current.max_repr) if current else None
        if current is None or newest is None:
            continue
        fp = fingerprint(FRESHNESS_DEADLINE, asset_key)
        out.evaluated.add(fp)
        scanned = current.measured_at.astimezone(UTC).replace(tzinfo=None)
        closed = _closed_days_between(newest, scanned, ctx.people.closed_weekdays)
        age = (scanned - newest).total_seconds() / 3600 - 24 * closed
        if age <= max_hours:
            continue
        out.observations.append(
            Observation(
                fingerprint=fp,
                category=FindingCategory.TIME_SERIES,
                severity=s.severity_freshness_deadline,
                title=(
                    f"{table.ref} is late: newest {column_name} is {age:,.0f} h old "
                    f"(deadline {max_hours:g} h)"
                ),
                description=(
                    f"The newest {table.ref}.{column_name} is {current.max_repr}, {age:,.0f} "
                    f"hours before the scan"
                    + (f" (not counting {closed} closed days)" if closed else "")
                    + f". People set a deadline of {max_hours:g} hours for this table."
                ),
                evidence={
                    "column": column_name,
                    "newest_value": current.max_repr,
                    "age_hours": round(age, 1),
                    "deadline_hours": max_hours,
                    "closed_days_skipped": closed,
                },
                asset_key=asset_key,
                column_key=column.column_key,
            )
        )
    return out


def _moment(value: str | None) -> datetime | None:
    """A measured time as a naive UTC datetime (the same reading reconciliation uses)."""
    found = comparable(value, TypeFamily.TIMESTAMP)
    return found if isinstance(found, datetime) else None


def _closed_days_between(start: datetime, end: datetime, closed: frozenset[int]) -> int:
    """Closed weekdays strictly after ``start``'s date, up to and including ``end``'s."""
    if not closed or end <= start:
        return 0
    days, day = 0, start.date() + timedelta(days=1)
    while day <= end.date():
        days += day.weekday() in closed
        day += timedelta(days=1)
    return days


CHECKS = [
    Check(VOLUME_DROP, "condition", "far fewer new rows than usual", volume_drop),
    Check(STALE_TABLE, "condition", "a regularly updated table stopped updating", stale_table),
    Check(
        FRESHNESS_DEADLINE, "condition", "later than the deadline people set", freshness_deadline
    ),
]
