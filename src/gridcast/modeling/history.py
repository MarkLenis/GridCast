"""History input for training and backtest: database layout or an ods001 export (Parquet or CSV).

Both are read through `data.frames.FIELDS`, the one source-to-database column map,
so the Azure ML data asset (database layout) and a raw Elia export load the same way.
A snapshot may also carry day-ahead weather per interval (`domain.weather.VARIABLES`
model names), which weather feature sets need.
"""

import hashlib
from datetime import date
from pathlib import Path

import pandas as pd

from gridcast.data.frames import FIELDS
from gridcast.domain.contract import TIMEZONE, day_intervals
from gridcast.domain.metrics import (
    ELIA_DAY_AHEAD,
    ELIA_DAY_AHEAD_P10,
    ELIA_DAY_AHEAD_P90,
    ELIA_WEEK_AHEAD,
)
from gridcast.domain.weather import VARIABLES
from gridcast.errors import InsufficientDataError

# Database column names (see data.frames).
TIMESTAMP = "interval_start"
SOURCE_LOAD = "load_mw"
LOAD = "load"
ELIA_COLUMNS = {
    "week_ahead_p50": ELIA_WEEK_AHEAD,
    "day_ahead_p50": ELIA_DAY_AHEAD,
    "day_ahead_p10": ELIA_DAY_AHEAD_P10,
    "day_ahead_p90": ELIA_DAY_AHEAD_P90,
}
WEATHER_COLUMNS = tuple(VARIABLES.values())


def prepare_history(raw: pd.DataFrame) -> pd.DataFrame:
    """Index by UTC interval start, keep load and Elia forecasts, sort, drop duplicates.

    Accepts the database layout or Elia field names (renamed via `FIELDS`).
    """
    raw = raw.rename(columns=FIELDS)
    missing = {TIMESTAMP, SOURCE_LOAD, *ELIA_COLUMNS}.difference(raw.columns)
    if missing:
        raise InsufficientDataError(f"history lacks columns {sorted(missing)}")
    index = pd.DatetimeIndex(pd.to_datetime(raw[TIMESTAMP], utc=True), name="interval_start")
    weather = [c for c in WEATHER_COLUMNS if c in raw.columns]
    frame = raw[[SOURCE_LOAD, *ELIA_COLUMNS, *weather]].astype(float).set_axis(index)
    frame = frame.rename(columns={SOURCE_LOAD: LOAD, **ELIA_COLUMNS}).sort_index(kind="stable")
    return frame[~frame.index.duplicated(keep="last")]


def read_raw(path: Path) -> pd.DataFrame:
    if path.suffix == ".parquet":
        return pd.read_parquet(path)
    with path.open(encoding="utf-8") as handle:
        header = handle.readline()
    return pd.read_csv(path, sep=";" if header.count(";") > header.count(",") else ",")


def read_history(path: Path, weather: pd.DataFrame | None = None) -> pd.DataFrame:
    """History from `path`; `weather` per interval replaces any weather the file carries."""
    history = prepare_history(read_raw(path))
    return history if weather is None else with_weather(history, weather)


def with_weather(history: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """History with weather columns aligned to its intervals (missing where unknown)."""
    columns = [c for c in WEATHER_COLUMNS if c in weather.columns]
    aligned = weather[columns].reindex(history.index)
    return pd.concat([history.drop(columns=columns, errors="ignore"), aligned], axis=1)


def history_weather(history: pd.DataFrame) -> pd.DataFrame | None:
    """The weather columns of a history frame, or None when it carries no weather."""
    columns = [c for c in WEATHER_COLUMNS if c in history.columns]
    if not columns or history[columns].isna().all().all():
        return None
    return history[columns]


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def last_complete_day(load: pd.Series) -> date:
    """Latest local day whose every interval has a measured load."""
    known = load.dropna()
    if known.empty:
        raise InsufficientDataError("no measured load")
    counts = known.groupby(pd.DatetimeIndex(known.index).tz_convert(TIMEZONE).date).size()
    days: list[date] = sorted(counts.index, reverse=True)
    for day in days:
        if counts[day] == len(day_intervals(day)):
            return day
    raise InsufficientDataError("no complete day of measured load")
