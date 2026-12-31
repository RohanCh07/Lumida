"""Robust statistics for "is this value unusual compared with its own history?".

Median and MAD (median absolute deviation) instead of mean and standard deviation: one odd
day in the history doesn't distort what "normal" means.
"""

import math
from collections.abc import Sequence
from statistics import median

# Scales MAD to be comparable with a standard deviation for normally distributed data.
MAD_TO_SIGMA = 1.4826


def mad(values: Sequence[float]) -> float:
    centre = median(values)
    return median(abs(v - centre) for v in values)


def robust_z(value: float, history: Sequence[float], min_spread: float) -> float:
    """How many "typical spreads" ``value`` sits above the history's median."""
    spread = max(MAD_TO_SIGMA * mad(history), min_spread)
    return (value - median(history)) / spread


def volume_noise(usual: float) -> float:
    """Normal day-to-day variation in a count of independently arriving rows: about the
    square root of the usual count (±3 for 9 rows a day, ±6.4 for 41)."""
    return math.sqrt(usual)


def is_volume_drop(added: int, usual: float, ratio: float, noise_sigmas: float) -> bool:
    """Far fewer rows than usual: below ``ratio`` of the usual, and further below it than
    ``noise_sigmas`` times the normal noise, so a slow day on a small table isn't a drop.
    No new rows at all is always a drop (callers skip tables that usually gain < 5)."""
    if usual <= 0:
        return False
    if added <= 0:
        return True
    return added < ratio * usual and usual - added > noise_sigmas * volume_noise(usual)
