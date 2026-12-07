"""Model features for the forecast contract.

`build_features` is the only feature code: training, backtest, the daily run
and the API all call it. Every row for target day D uses load observed before
the data cutoff of D's run (local midnight of D-1), so the most recent load
day is D-2. D-2 itself is read by an evening run before ods001 refreshes, so
its last hours may be missing at issue time: only D-2 before 22:00 local is
used, in training and serving alike. Lags are taken by local day and slot
rather than by a fixed number of hours, so DST days line up by wall-clock time.

Reference days (`ref_*`) pick past days that behave like D: recent Sundays
for a public holiday, the same days of earlier Christmas breaks for a
Christmas day, and recent ordinary days of the same weekday otherwise, so a
holiday is never the reference of the ordinary day a week after it.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pandas as pd

from gridcast.domain.calendar import (
    christmas_break,
    is_bridge_day,
    is_christmas_break,
    is_holiday,
)
from gridcast.domain.contract import INTERVAL, TIMEZONE, day_intervals

SLOTS_PER_DAY = 96
WEEKDAY_LAGS = (7, 14, 21, 28)
FRESHEST_LAG = 2  # D-1 is the issue day and is not used
FRESHEST_DAY_END = time(22, 0)  # D-2 is used only before this local time
FRESHEST_DAY_SLOTS = (FRESHEST_DAY_END.hour * 60 + FRESHEST_DAY_END.minute) // (
    INTERVAL.seconds // 60
)
SUNDAY = 6
REFERENCE_DAYS = 4  # reference days averaged in ref_mean
REFERENCE_SEARCH_DAYS = 84  # how far back ordinary and holiday references are sought
REFERENCE_MIN_LAG = FRESHEST_LAG + 1  # whole days only: D-2 is partly unknown
DECEMBER = 12
DAYS_PER_YEAR = 365.25

CALENDAR_FEATURES = (
    "slot",
    "weekday",
    "day_of_year",
    "holiday",
    "bridge",
    "christmas",
)
V1_LOAD_FEATURES = ("load_d2", "load_d7", "load_weekday_mean", "level_d2", "level_d7")
REFERENCE_FEATURES = ("ref_d7", "ref_mean", "ref_level")
EXTRA_LOAD_FEATURES = ("load_d3", "trend_d2_d9")
EXTRA_CALENDAR_FEATURES = ("doy_sin", "doy_cos")
LOAD_FEATURES = V1_LOAD_FEATURES + REFERENCE_FEATURES + EXTRA_LOAD_FEATURES
FEATURE_SETS: dict[str, tuple[str, ...]] = {
    "v1": CALENDAR_FEATURES + V1_LOAD_FEATURES,
    # Calendar-aware references in place of the plain weekly lags.
    "refs": (*CALENDAR_FEATURES, "load_d2", "level_d2", *REFERENCE_FEATURES),
    "refs+lags": CALENDAR_FEATURES + V1_LOAD_FEATURES + REFERENCE_FEATURES,
    "v1+d3": (*CALENDAR_FEATURES, *V1_LOAD_FEATURES, "load_d3"),
    "v1+trend": (*CALENDAR_FEATURES, *V1_LOAD_FEATURES, "trend_d2_d9"),
    "v1+doy": (*CALENDAR_FEATURES, *EXTRA_CALENDAR_FEATURES, *V1_LOAD_FEATURES),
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


def is_special_day(day: date) -> bool:
    return is_holiday(day) or is_bridge_day(day) or is_christmas_break(day)


def _same_date(day: date, years_back: int) -> date | None:
    try:
        return day.replace(year=day.year - years_back)
    except ValueError:  # 29 February
        return None


def reference_days(day: date) -> list[date]:
    """Up to `REFERENCE_DAYS` whole past days that behave like `day`, most recent first."""
    if is_christmas_break(day):
        if is_holiday(day):  # 25 December, 1 January: the same date in earlier years
            years = (_same_date(day, k) for k in range(1, REFERENCE_DAYS + 1))
            picks = [d for d in years if d is not None]
        else:  # the same day of earlier breaks, which all start on a Monday
            start = christmas_break(day.year if day.month == DECEMBER else day.year - 1)[0]
            offset = day - start
            earlier = (christmas_break(start.year - k)[0] + offset for k in range(1, 5))
            picks = [d for d in earlier if not is_holiday(d)]
    else:
        back = (day - timedelta(days=k) for k in range(REFERENCE_MIN_LAG, REFERENCE_SEARCH_DAYS))
        if is_holiday(day):
            picks = [d for d in back if d.weekday() == SUNDAY and not is_special_day(d)]
        else:
            picks = [d for d in back if d.weekday() == day.weekday() and not is_special_day(d)]
    return picks[:REFERENCE_DAYS]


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
    picked = {day: reference_days(day) for day in days}
    row_references = [picked[day] for day in row_day]

    def reference_day(position: int) -> np.ndarray:
        return np.array(
            [refs[position] if len(refs) > position else date.min for refs in row_references]
        )

    def reference(position: int) -> np.ndarray:
        keys = pd.MultiIndex.from_arrays([reference_day(position), slots])
        return cells.reindex(keys).to_numpy(dtype=float)

    references = pd.DataFrame({k: reference(k) for k in range(REFERENCE_DAYS)})
    reference_level = pd.DataFrame(
        {k: level.reindex(reference_day(k)).to_numpy(dtype=float) for k in range(REFERENCE_DAYS)}
    )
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
            "load_d3": lag(FRESHEST_LAG + 1),
            # same weekday, same hours: D-2 and D-9 before 22:00
            "trend_d2_d9": on_day(early_level, FRESHEST_LAG)
            - on_day(early_level, FRESHEST_LAG + 7),
            "ref_d7": references[0].to_numpy(),
            "ref_mean": references.mean(axis=1).to_numpy(),
            "ref_level": reference_level.mean(axis=1).to_numpy(),
        },
        index=starts,
    )
    angle = 2 * np.pi * features["day_of_year"].to_numpy() / DAYS_PER_YEAR
    features["doy_sin"], features["doy_cos"] = np.sin(angle), np.cos(angle)
    return features[list(CALENDAR_FEATURES + EXTRA_CALENDAR_FEATURES + LOAD_FEATURES)]


def naive_forecast(features: pd.DataFrame) -> pd.Series:
    """Benchmark: the same local slot one week earlier."""
    return features["load_d7"].rename("naive")
