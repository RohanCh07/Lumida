"""Detection tuning: named constants with documented defaults (docs/design/detection.md).
None of these are facts about anyone's data; they set how surprising a change must be."""

from dataclasses import dataclass

from lumida.graph.models import Severity


@dataclass(frozen=True)
class DetectionSettings:
    # --- history ------------------------------------------------------------------------
    baseline_scans: int = 14  # how many earlier scans form "normal"
    min_history_scans: int = 7  # fewer than this: statistical checks say "still learning"
    event_lookback_days: int = 7  # structural changes this recent become findings

    # --- statistics -----------------------------------------------------------------------
    # Robust z-score: (value - median) / (1.4826 * MAD), with a floor on the spread so a
    # perfectly flat history doesn't make every tiny wobble "infinitely" unusual.
    robust_z_threshold: float = 4.0
    null_rate_min_spread: float = 0.005  # 0.5 percentage points
    null_rate_min_increase: float = 0.02  # and the rise must be at least 2 points
    null_rate_high_increase: float = 0.2  # >= 20 points: high severity
    magnitude_jump_factor: float = 10.0  # max suddenly 10x the largest value ever seen

    # --- volume / freshness -------------------------------------------------------------
    volume_drop_ratio: float = 0.6  # new rows below 60% of the usual for that weekday
    volume_min_baseline_rows: int = 5  # ignore tables that normally gain fewer rows
    # ... and the drop must exceed this many times the natural noise of a count (about
    # sqrt(usual)); seen 2026-10-10: 3 sign-ups vs the usual 9 flagged as a failed load.
    volume_noise_sigmas: float = 3.0
    # One earlier scan on the same weekday beats an all-days median that ignores the weekly
    # pattern (seen 2026-10-07: a quiet Monday flagged against the all-days median).
    min_same_weekday_samples: int = 1  # else compare with all days
    freshness_min_regularity: float = 0.8  # column advanced in >= 80% of earlier scans
    # A clock whose newest value lands within +/- this many minutes of the same time of day
    # every scan is a scheduled batch load; otherwise rows "trickle" in.
    freshness_batch_tolerance_minutes: float = 60.0
    # Trickle tables are only judged stale if they usually gain at least this many rows per
    # scan; with fewer, a day without new rows is chance (seen 2026-10-08: tiny-lab
    # customers, 0-1 sign-ups a day, flagged "stopped updating" twice).
    freshness_min_trickle_rows: int = 5
    # Volume and freshness are only judged when the latest scan is at least this long after
    # the previous one: a second run on the same day would otherwise see "0 new rows" and
    # "nothing moved" everywhere.
    time_series_min_gap_hours: float = 20.0
    # Which business day a scan covers: the day this many hours before it (a 03:00 scan
    # covers yesterday). Used with the closed weekdays people tell us about (2.7).
    closed_day_offset_hours: float = 12.0

    # --- normal from the dates in the data (before there are enough scans) ---------------
    # Rows counted per day by a "when it happened" column (see detection/early.py). An
    # estimate (rows may have been changed or deleted since), so it takes a bigger change.
    early_window_days: int = 60  # how far back to count
    early_min_days: int = 14  # days of data needed before anything is judged
    early_min_same_weekday: int = 2  # earlier days of that weekday to compare with
    early_weekday_regularity: float = 0.8  # a weekday counts as "usually has rows" from here
    early_volume_drop_ratio: float = 0.4  # below 40% of the usual (60% with real history)
    early_stale_days: int = 2  # expected days without rows; 1 could be a load that runs later
    early_null_recent_days: int = 7  # a jump in empty values must have started this recently
    early_null_min_increase: float = 0.1  # and be at least 10 points
    early_null_min_spread: float = 0.02
    early_null_min_rows: int = 20  # days with fewer rows have no meaningful share
    early_null_min_empty: int = 5
    early_null_max_columns: int = 60  # per table

    # --- columns stored as the wrong type (detection/column_types.py) ---------------------
    wrong_type_sample_rows: int = 10_000  # rows read per table (inside the database)
    wrong_type_min_values: int = 20  # filled values needed to judge a column
    wrong_type_min_share: float = 0.95  # of them, how many must look like the better type
    wrong_type_min_numbers: int = 10  # fewer different numbers in a text column are codes
    wrong_type_mixed_share: float = 0.01  # a second way of writing counts from this share

    # --- row-level outliers (Stage 2.5, computed inside the customer database) -----------
    # A row is an outlier if its value is far above the column's median on a log scale:
    # more than `outlier_sigmas` robust spreads AND at least `outlier_min_ratio` x the median.
    outlier_sigmas: float = 6.0
    outlier_min_ratio: float = 20.0
    outlier_min_spread: float = 0.1  # floor for the log-scale spread (near-constant columns)
    outlier_min_rows: int = 100  # tables smaller than this aren't judged
    outlier_sample_size: int = 20  # primary keys of the most extreme rows kept as evidence
    outlier_max_columns: int = 200  # per run, to bound the cost on wide databases

    # --- severities ----------------------------------------------------------------------
    severity_column_removed: Severity = Severity.HIGH
    severity_type_family_changed: Severity = Severity.HIGH
    severity_type_detail_changed: Severity = Severity.LOW  # e.g. varchar(20) -> varchar(50)
    severity_nullability_changed: Severity = Severity.LOW
    severity_primary_key_removed: Severity = Severity.HIGH
    severity_missing_primary_key: Severity = Severity.MEDIUM
    severity_unindexed_foreign_key: Severity = Severity.LOW
    severity_value_anomaly: Severity = Severity.MEDIUM
    severity_duplicates: Severity = Severity.HIGH
    severity_volume_drop: Severity = Severity.HIGH
    severity_stale: Severity = Severity.HIGH
    severity_row_outlier: Severity = Severity.MEDIUM
    severity_freshness_deadline: Severity = Severity.HIGH
    severity_early: Severity = Severity.MEDIUM  # an estimate from the dates in the data
    severity_wrong_type: Severity = Severity.LOW  # stored oddly, but every value is readable
    severity_wrong_type_broken: Severity = Severity.MEDIUM  # some values already can't be read


DEFAULT_DETECTION_SETTINGS = DetectionSettings()
