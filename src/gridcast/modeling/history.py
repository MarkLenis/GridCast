"""History input for training and backtest: an ods001 export (Parquet or CSV)."""

import hashlib
from datetime import date
from pathlib import Path

import pandas as pd

from gridcast.domain.contract import TIMEZONE, day_intervals
from gridcast.domain.metrics import (
    ELIA_DAY_AHEAD,
    ELIA_DAY_AHEAD_P10,
    ELIA_DAY_AHEAD_P90,
    ELIA_WEEK_AHEAD,
)
from gridcast.errors import InsufficientDataError

TIMESTAMP = "datetime"
SOURCE_LOAD = "totalload"
LOAD = "load"
ELIA_COLUMNS = {
    "weekaheadforecast": ELIA_WEEK_AHEAD,
    "dayaheadforecast": ELIA_DAY_AHEAD,
    "dayaheadconfidence10": ELIA_DAY_AHEAD_P10,
    "dayaheadconfidence90": ELIA_DAY_AHEAD_P90,
}


def prepare_history(raw: pd.DataFrame) -> pd.DataFrame:
    """Index by UTC interval start, keep load and Elia forecasts, sort, drop duplicates."""
    missing = {TIMESTAMP, SOURCE_LOAD, *ELIA_COLUMNS}.difference(raw.columns)
    if missing:
        raise InsufficientDataError(f"history lacks columns {sorted(missing)}")
    index = pd.DatetimeIndex(pd.to_datetime(raw[TIMESTAMP], utc=True), name="interval_start")
    frame = raw[[SOURCE_LOAD, *ELIA_COLUMNS]].astype(float).set_axis(index)
    frame = frame.rename(columns={SOURCE_LOAD: LOAD, **ELIA_COLUMNS}).sort_index(kind="stable")
    return frame[~frame.index.duplicated(keep="last")]


def read_history(path: Path) -> pd.DataFrame:
    if path.suffix == ".parquet":
        raw = pd.read_parquet(path)
    else:
        with path.open(encoding="utf-8") as handle:
            header = handle.readline()
        raw = pd.read_csv(path, sep=";" if header.count(";") > header.count(",") else ",")
    return prepare_history(raw)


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
