"""Model features for the forecast contract.

`build_features` is the only feature code: training, backtest, the daily run
and the API all call it. Every row for target day D uses load observed before
the data cutoff of D's run (local midnight of D-1), so the most recent load
day is D-2. D-2 itself is read by an evening run before ods001 refreshes, so
its last hours may be missing at issue time: only D-2 before 22:00 local is
used, in training and serving alike. Lags are taken by local day and slot
rather than by a fixed number of hours, so DST days line up by wall-clock time.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pandas as pd

from gridcast.domain.calendar import is_bridge_day, is_christmas_break, is_holiday
from gridcast.domain.contract import INTERVAL, TIMEZONE, day_intervals

SLOTS_PER_DAY = 96
WEEKDAY_LAGS = (7, 14, 21, 28)
FRESHEST_LAG = 2  # D-1 is the issue day and is not used
FRESHEST_DAY_END = time(22, 0)  # D-2 is used only before this local time
FRESHEST_DAY_SLOTS = (FRESHEST_DAY_END.hour * 60 + FRESHEST_DAY_END.minute) // (
    INTERVAL.seconds // 60
)

CALENDAR_FEATURES = (
    "slot",
    "weekday",
    "day_of_year",
    "holiday",
    "bridge",
    "christmas",
)
LOAD_FEATURES = ("load_d2", "load_d7", "load_weekday_mean", "level_d2", "level_d7")
FEATURE_SETS: dict[str, tuple[str, ...]] = {
    "v1": CALENDAR_FEATURES + LOAD_FEATURES,
    # Control model that must fail the gate: no weekday and no weekly lags.
    "no-weekday": ("slot", "day_of_year", "holiday", "bridge", "christmas", "load_d2", "level_d2"),
}


def slot_of(moments: pd.DatetimeIndex) -> np.ndarray:
    """Local 15-minute slot of the day, 0..95; DST repeats map to the same slot."""
    local = moments.tz_convert(TIMEZONE)
    minutes = local.hour * 60 + local.minute
    return np.asarray(minutes // (INTERVAL.seconds // 60), dtype=np.int64)


def load_cutoff(target_day: date) -> datetime:
    """UTC instant before which load is used for `target_day`: D-2 at 22:00 local."""
    freshest = target_day - timedelta(days=FRESHEST_LAG)
    return datetime.combine(freshest, FRESHEST_DAY_END, TIMEZONE).astimezone(UTC)


def load_grid(load: pd.Series) -> pd.DataFrame:
    """Load as local day x slot, averaging the repeated hour of autumn DST days."""
    index = pd.DatetimeIndex(load.index)
    frame = pd.DataFrame(
        {
            "day": index.tz_convert(TIMEZONE).date,
            "slot": slot_of(index),
            "load": load.to_numpy(dtype=float),
        }
    )
    grid = frame.pivot_table(index="day", columns="slot", values="load", aggfunc="mean")
    return grid.reindex(columns=range(SLOTS_PER_DAY))


def build_features(load: pd.Series, target_days: Sequence[date]) -> pd.DataFrame:
    """Feature rows for every interval of `target_days`, indexed by UTC interval start.

    `load` is measured load in MW indexed by UTC interval start. Values at or
    after the latest target day's data cutoff are dropped before anything else.
    """
    days = sorted(set(target_days))
    if not days:
        raise ValueError("no target days")
    cutoff = load_cutoff(days[-1])  # earlier than the run's contract cutoff
    known = load[pd.DatetimeIndex(load.index) < pd.Timestamp(cutoff)].dropna()
    grid = load_grid(known)
    cells = grid.stack()
    level = grid.mean(axis=1)
    early_level = grid.iloc[:, :FRESHEST_DAY_SLOTS].mean(axis=1)

    starts = pd.DatetimeIndex(
        [t for day in days for t in day_intervals(day)], name="interval_start"
    )
    row_day = np.array([day for day in days for _ in day_intervals(day)])
    slots = slot_of(starts)

    def lag(days_back: int) -> np.ndarray:
        keys = pd.MultiIndex.from_arrays([row_day - timedelta(days=days_back), slots])
        return cells.reindex(keys).to_numpy(dtype=float)

    def on_day(levels: pd.Series, days_back: int) -> np.ndarray:
        return levels.reindex(row_day - timedelta(days=days_back)).to_numpy(dtype=float)

    weekly = pd.DataFrame({k: lag(k) for k in WEEKDAY_LAGS})
    calendar = pd.DataFrame(
        {
            "weekday": [d.weekday() for d in days],
            "day_of_year": [d.timetuple().tm_yday for d in days],
            "holiday": [int(is_holiday(d)) for d in days],
            "bridge": [int(is_bridge_day(d)) for d in days],
            "christmas": [int(is_christmas_break(d)) for d in days],
        },
        index=days,
    ).reindex(row_day)

    features = pd.DataFrame(
        {
            "slot": slots,
            **{name: calendar[name].to_numpy() for name in calendar.columns},
            "load_d2": np.where(slots < FRESHEST_DAY_SLOTS, lag(FRESHEST_LAG), np.nan),
            "load_d7": lag(7),
            "load_weekday_mean": weekly.mean(axis=1).to_numpy(),
            "level_d2": on_day(early_level, FRESHEST_LAG),
            "level_d7": on_day(level, 7),
        },
        index=starts,
    )
    return features[list(CALENDAR_FEATURES + LOAD_FEATURES)]


def naive_forecast(features: pd.DataFrame) -> pd.Series:
    """Benchmark: the same local slot one week earlier."""
    return features["load_d7"].rename("naive")
