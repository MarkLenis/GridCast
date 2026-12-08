"""Model features for the forecast contract.

`build_features` is the only feature code: training, backtest, the daily run
and the API all call it. Every row for target day D uses load observed before
the data cutoff of D's run (local midnight of D-1), so the most recent load
day is D-2. D-2 itself is read by an evening run before ods001 refreshes, so
its last hours may be missing at issue time: only D-2 before 22:00 local is
used, in training and serving alike. Lags are taken by local day and slot
rather than by a fixed number of hours, so DST days line up by wall-clock time.

Reference days (`ref_*`) pick recent past days that behave like D: Sundays
for a public holiday, days of the same weekday otherwise, skipping holidays,
bridge days and Christmas holidays (the latter count only for Christmas
days), so a holiday is never the reference of the ordinary day after it.

Weather features come from `weather`, national day-ahead weather per interval
(`domain.weather`): every value was forecast before the issue time of its own
day, so D and all earlier days are known at D's issue time. The load lags carry
the weather of their own days, so D's weather enters also as the difference to
the reference days.
"""

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pandas as pd

from gridcast.domain.calendar import is_bridge_day, is_christmas_break, is_holiday
from gridcast.domain.contract import INTERVAL, TIMEZONE, day_intervals
from gridcast.domain.weather import VARIABLES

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
MIN_WEATHER_SHARE = 0.9  # share of a day's intervals with weather for a daily mean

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
LOAD_FEATURES = (*V1_LOAD_FEATURES, *REFERENCE_FEATURES, "load_d3")
TEMPERATURE_FEATURES = (
    "temperature",
    "temp_mean",
    "temp_mean_d1",
    "temp_ref_delta",
    "temp_d7_delta",
)
# Radiation, cloud and wind were measured and did not help on top of temperature
# (docs/model-v2.md); they stay available for experiments.
WEATHER_FEATURES = (
    *TEMPERATURE_FEATURES,
    "solar",
    "solar_ref_delta",
    "cloud_cover",
    "wind_speed",
)
FEATURE_SETS: dict[str, tuple[str, ...]] = {
    "v1": CALENDAR_FEATURES + V1_LOAD_FEATURES,
    # v1 plus calendar-aware reference days and the last whole day (D-3).
    "v1.1": CALENDAR_FEATURES + LOAD_FEATURES,
    # Control model that must fail the gate: no weekday and no weekly lags.
    "no-weekday": ("slot", "day_of_year", "holiday", "bridge", "christmas", "load_d2", "level_d2"),
    # v1.1 plus day-ahead temperature: level, inertia and the difference to the lag days.
    "v2": CALENDAR_FEATURES + LOAD_FEATURES + TEMPERATURE_FEATURES,
}
WEATHER_SETS = frozenset(
    name for name, columns in FEATURE_SETS.items() if set(columns) & set(WEATHER_FEATURES)
)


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


def reference_days(day: date) -> list[date]:
    """Up to `REFERENCE_DAYS` whole past days that behave like `day`, most recent first."""
    back = [day - timedelta(days=k) for k in range(REFERENCE_MIN_LAG, REFERENCE_SEARCH_DAYS)]
    if is_holiday(day):
        picks = [d for d in back if d.weekday() == SUNDAY and not is_special_day(d)]
    elif is_christmas_break(day):  # earlier break days count, holidays do not
        picks = [d for d in back if d.weekday() == day.weekday() and not is_holiday(d)]
    else:
        picks = [d for d in back if d.weekday() == day.weekday() and not is_special_day(d)]
    return picks[:REFERENCE_DAYS]


def build_features(
    load: pd.Series, target_days: Sequence[date], weather: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Feature rows for every interval of `target_days`, indexed by UTC interval start.

    `load` is measured load in MW indexed by UTC interval start. Values at or
    after the latest target day's data cutoff are dropped before anything else.
    `weather` is day-ahead weather per interval (`domain.weather.per_interval`);
    without it the weather features are missing.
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
            "ref_d7": references[0].to_numpy(),
            "ref_mean": references.mean(axis=1).to_numpy(),
            "ref_level": reference_level.mean(axis=1).to_numpy(),
            "load_d3": lag(REFERENCE_MIN_LAG),  # the last whole day, also after 22:00
            **weather_features(weather, starts, row_day, slots, reference_day),
        },
        index=starts,
    )
    return features[list(CALENDAR_FEATURES + LOAD_FEATURES + WEATHER_FEATURES)]


def weather_features(
    weather: pd.DataFrame | None,
    starts: pd.DatetimeIndex,
    row_day: np.ndarray,
    slots: np.ndarray,
    reference_day: Callable[[int], np.ndarray],
) -> dict[str, np.ndarray]:
    """Weather columns for the rows; all missing without `weather`."""
    if weather is None:
        return {name: np.full(len(starts), np.nan) for name in WEATHER_FEATURES}
    frame = weather.reindex(columns=list(VARIABLES.values()))
    moments = pd.DatetimeIndex(frame.index)
    by_day = frame.set_axis(
        pd.MultiIndex.from_arrays([moments.tz_convert(TIMEZONE).date, slot_of(moments)])
    )
    by_day = by_day[~by_day.index.duplicated(keep="first")]  # autumn DST: first pass of the hour
    counts = by_day["temperature"].notna().groupby(level=0).sum()
    daily = by_day["temperature"].groupby(level=0).mean()
    expected = pd.Series([len(day_intervals(d)) for d in daily.index], index=daily.index)
    daily = daily.where(counts >= MIN_WEATHER_SHARE * expected)

    def cell(column: str, days: np.ndarray) -> np.ndarray:
        keys = pd.MultiIndex.from_arrays([days, slots])
        return by_day[column].reindex(keys).to_numpy(dtype=float)

    def mean_on(days: np.ndarray) -> np.ndarray:
        return daily.reindex(days).to_numpy(dtype=float)

    temp_mean = mean_on(row_day)
    references = range(REFERENCE_DAYS)
    reference_temp = pd.DataFrame({k: mean_on(reference_day(k)) for k in references}).mean(axis=1)
    reference_solar = pd.DataFrame({k: cell("solar", reference_day(k)) for k in references})
    solar = frame["solar"].reindex(starts).to_numpy(dtype=float)
    return {
        "temperature": frame["temperature"].reindex(starts).to_numpy(dtype=float),
        "temp_mean": temp_mean,
        "temp_mean_d1": mean_on(row_day - timedelta(days=1)),
        "temp_ref_delta": temp_mean - reference_temp.to_numpy(),
        "temp_d7_delta": temp_mean - mean_on(row_day - timedelta(days=7)),
        "solar": solar,
        "solar_ref_delta": solar - reference_solar.mean(axis=1).to_numpy(),
        "cloud_cover": frame["cloud_cover"].reindex(starts).to_numpy(dtype=float),
        "wind_speed": frame["wind_speed"].reindex(starts).to_numpy(dtype=float),
    }


def naive_forecast(features: pd.DataFrame) -> pd.Series:
    """Benchmark: the same local slot one week earlier."""
    return features["load_d7"].rename("naive")
