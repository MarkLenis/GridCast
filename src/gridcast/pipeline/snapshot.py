"""Training snapshot: validated history as an ods001-shaped Parquet file with a content version.

The file is what `gridcast backtest` and `gridcast train` read, so a data asset
version in Azure ML can be replayed on a laptop with the same commands.
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import Connection

from gridcast.modeling.history import (
    ELIA_COLUMNS,
    LOAD,
    SOURCE_LOAD,
    TIMESTAMP,
    last_complete_day,
    read_history,
)
from gridcast.storage import repository

# Database column -> internal history column (see modeling.history).
_FROM_DATABASE = {
    "load_mw": LOAD,
    "week_ahead_p50": ELIA_COLUMNS["weekaheadforecast"],
    "day_ahead_p50": ELIA_COLUMNS["dayaheadforecast"],
    "day_ahead_p10": ELIA_COLUMNS["dayaheadconfidence10"],
    "day_ahead_p90": ELIA_COLUMNS["dayaheadconfidence90"],
}
_TO_SOURCE = {LOAD: SOURCE_LOAD, **{v: k for k, v in ELIA_COLUMNS.items()}}
_EARLIEST = datetime(2000, 1, 1, tzinfo=UTC)
_LATEST = datetime(2100, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Snapshot:
    path: Path
    version: str
    sha256: str
    rows: int
    last_day: date


def history_from_database(conn: Connection) -> pd.DataFrame:
    """Stored load and Elia forecasts in the internal history layout."""
    stored = repository.read_load(conn, _EARLIEST, _LATEST)
    return stored[list(_FROM_DATABASE)].rename(columns=_FROM_DATABASE)


def to_source_layout(history: pd.DataFrame) -> pd.DataFrame:
    """Internal history -> ods001 columns, readable by `read_history`."""
    frame = history[list(_TO_SOURCE)].rename(columns=_TO_SOURCE)
    frame.index = pd.DatetimeIndex(frame.index).tz_convert(UTC)
    return frame.rename_axis(TIMESTAMP).reset_index()


def content_digest(frame: pd.DataFrame) -> str:
    """SHA-256 of the values, independent of the Parquet writer."""
    hashed = pd.util.hash_pandas_object(frame, index=False).to_numpy()
    return hashlib.sha256(hashed.tobytes()).hexdigest()


def write_snapshot(history: pd.DataFrame, out: Path) -> Snapshot:
    """Write the snapshot; its version is `<last complete day>-<digest prefix>`."""
    frame = to_source_layout(history)
    last_day = last_complete_day(history[LOAD])
    digest = content_digest(frame)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out, index=False)
    return Snapshot(out, f"{last_day:%Y%m%d}-{digest[:8]}", digest, len(frame), last_day)


def snapshot_file(source: Path, out: Path) -> Snapshot:
    return write_snapshot(read_history(source), out)
