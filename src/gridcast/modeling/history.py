"""History input for training and backtest: database layout or an ods001 export (Parquet or CSV).

Both are read through `data.frames.FIELDS`, the one source-to-database column map,
so the Azure ML data asset (database layout) and a raw Elia export load the same way.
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


def prepare_history(raw: pd.DataFrame) -> pd.DataFrame:
    """Index by UTC interval start, keep load and Elia forecasts, sort, drop duplicates.

    Accepts the database layout or Elia field names (renamed via `FIELDS`).
    """
    raw = raw.rename(columns=FIELDS)
    missing = {TIMESTAMP, SOURCE_LOAD, *ELIA_COLUMNS}.difference(raw.columns)
    if missing:
        raise InsufficientDataError(f"history lacks columns {sorted(missing)}")
    index = pd.DatetimeIndex(pd.to_datetime(raw[TIMESTAMP], utc=True), name="interval_start")
    frame = raw[[SOURCE_LOAD, *ELIA_COLUMNS]].astype(float).set_axis(index)
    frame = frame.rename(columns={SOURCE_LOAD: LOAD, **ELIA_COLUMNS}).sort_index(kind="stable")
    return frame[~frame.index.duplicated(keep="last")]


def read_raw(path: Path) -> pd.DataFrame:
    if path.suffix == ".parquet":
        return pd.read_parquet(path)
    with path.open(encoding="utf-8") as handle:
        header = handle.readline()
    return pd.read_csv(path, sep=";" if header.count(";") > header.count(",") else ",")


def read_history(path: Path) -> pd.DataFrame:
    return prepare_history(read_raw(path))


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
