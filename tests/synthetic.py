"""Synthetic ods001-shaped history: daily and weekly profile, slow level drift, noise."""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from gridcast.domain.contract import TIMEZONE, day_intervals, local_day_bounds
from gridcast.domain.metrics import (
    ACTUAL,
    ELIA_DAY_AHEAD,
    ELIA_DAY_AHEAD_P10,
    ELIA_DAY_AHEAD_P90,
    ELIA_WEEK_AHEAD,
    NAIVE,
    P10,
    P50,
    P90,
)
from gridcast.modeling.history import prepare_history


def synthetic_raw(first: date, days: int, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = local_day_bounds(first)[0]
    end = local_day_bounds(first + timedelta(days=days - 1))[1]
    index = pd.date_range(start, end, freq="15min", inclusive="left")
    local = index.tz_convert(TIMEZONE)
    hour = np.asarray(local.hour + local.minute / 60)
    weekend = np.asarray(local.day_of_week >= 5)
    day_number = np.asarray((local.normalize() - local[0].normalize()).days)
    level = np.cumsum(rng.normal(0, 40, days))[day_number]
    load = (
        10_000
        + 1_500 * np.sin((hour - 6) / 24 * 2 * np.pi)
        - 1_500 * weekend
        + level
        + rng.normal(0, 150, len(index))
    )
    return pd.DataFrame(
        {
            "datetime": index,
            "totalload": load,
            "weekaheadforecast": load + rng.normal(0, 300, len(index)),
            "dayaheadforecast": load + rng.normal(0, 200, len(index)),
            "dayaheadconfidence10": load - 250,
            "dayaheadconfidence90": load + 250,
        }
    )


def synthetic_history(first: date, days: int, seed: int = 0) -> pd.DataFrame:
    return prepare_history(synthetic_raw(first, days, seed))


def results_for(days: list[date], error: float = 10.0) -> pd.DataFrame:
    """Constant actual load with fixed errors per forecaster."""
    index = pd.DatetimeIndex([t for d in days for t in day_intervals(d)])
    actual = pd.Series(10_000.0, index=index)
    return pd.DataFrame(
        {
            ACTUAL: actual,
            P10: actual - 50,
            P50: actual + error,
            P90: actual + 50,
            NAIVE: actual + 4 * error,
            ELIA_WEEK_AHEAD: actual + 2 * error,
            ELIA_DAY_AHEAD: actual - error,
            ELIA_DAY_AHEAD_P10: actual + 5,
            ELIA_DAY_AHEAD_P90: actual + 60,
        }
    )
