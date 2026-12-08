"""Training snapshot: history in the database layout as Parquet, with a content version.

One column vocabulary end to end: the snapshot has the `grid_load` columns
(`interval_start`, `load_mw`, Elia forecasts), whether it comes from PostgreSQL or
from a raw ods001 export normalised by `data.frames.load_frame`, the function
ingestion uses. `gridcast backtest` and `gridcast train` read it as is.
With weather, the day-ahead weather per interval is added as extra columns, so
the data asset version covers the weather the model was trained on.
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import pandas as pd
from sqlalchemy import Connection

from gridcast.data.frames import VALUE_COLUMNS, load_frame
from gridcast.modeling.history import (
    LOAD,
    TIMESTAMP,
    WEATHER_COLUMNS,
    last_complete_day,
    prepare_history,
    read_raw,
)
from gridcast.storage import repository

COLUMNS = [TIMESTAMP, *VALUE_COLUMNS]
_EARLIEST = datetime(2000, 1, 1, tzinfo=UTC)
_LATEST = datetime(2100, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Snapshot:
    path: Path
    version: str
    sha256: str
    rows: int
    last_day: date


def from_database(conn: Connection) -> pd.DataFrame:
    """Every stored interval: measured load and Elia forecasts."""
    return repository.read_load(conn, _EARLIEST, _LATEST).reset_index()[COLUMNS]


def from_export(path: Path) -> pd.DataFrame:
    """A raw ods001 export (Parquet or CSV), normalised like ingested records."""
    records = cast(list[dict[str, Any]], read_raw(path).to_dict("records"))
    frame = load_frame(records)
    return frame.drop_duplicates(TIMESTAMP, keep="last")[COLUMNS]


def content_digest(frame: pd.DataFrame) -> str:
    """SHA-256 of the values, independent of the Parquet writer."""
    hashed = pd.util.hash_pandas_object(frame, index=False).to_numpy()
    return hashlib.sha256(hashed.tobytes()).hexdigest()


def add_weather(frame: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Snapshot rows with day-ahead weather per interval (missing where unknown)."""
    starts = pd.DatetimeIndex(pd.to_datetime(frame[TIMESTAMP], utc=True))
    columns = [c for c in WEATHER_COLUMNS if c in weather.columns]
    aligned = weather[columns].reindex(starts).reset_index(drop=True)
    return pd.concat([frame.reset_index(drop=True), aligned], axis=1)


def write_snapshot(frame: pd.DataFrame, out: Path, weather: pd.DataFrame | None = None) -> Snapshot:
    """Write the snapshot; its version is `<last complete day>-<digest prefix>`."""
    frame = frame.sort_values(TIMESTAMP, ignore_index=True)
    frame[TIMESTAMP] = pd.to_datetime(frame[TIMESTAMP], utc=True).dt.as_unit("ns")
    if weather is not None:
        frame = add_weather(frame, weather)
    last_day = last_complete_day(prepare_history(frame)[LOAD])
    digest = content_digest(frame)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out, index=False)
    return Snapshot(out, f"{last_day:%Y%m%d}-{digest[:8]}", digest, len(frame), last_day)
