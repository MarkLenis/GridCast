"""Elia records as a typed frame with one row per 15-minute interval."""

from typing import Any

import pandas as pd

# Source field -> column. ods001 calls measured load `totalload`, ods002 `measured`.
FIELDS = {
    "datetime": "interval_start",
    "resolutioncode": "resolution",
    "totalload": "load_mw",
    "measured": "load_mw",
    "dayaheadforecast": "day_ahead_p50",
    "dayaheadconfidence10": "day_ahead_p10",
    "dayaheadconfidence90": "day_ahead_p90",
    "weekaheadforecast": "week_ahead_p50",
    "mostrecentforecast": "most_recent_p50",
    "mostrecentconfidence10": "most_recent_p10",
    "mostrecentconfidence90": "most_recent_p90",
}
VALUE_COLUMNS = (
    "load_mw",
    "day_ahead_p10",
    "day_ahead_p50",
    "day_ahead_p90",
    "week_ahead_p50",
    "most_recent_p10",
    "most_recent_p50",
    "most_recent_p90",
)
COLUMNS = ("interval_start", "resolution", *VALUE_COLUMNS)


def load_frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    """Normalise Elia records; unknown fields are dropped, missing ones become null."""
    frame = pd.DataFrame.from_records(records).rename(columns=FIELDS)
    frame = frame.reindex(columns=list(COLUMNS))
    frame["interval_start"] = pd.to_datetime(frame["interval_start"], utc=True).dt.as_unit("ns")
    frame["resolution"] = frame["resolution"].astype("string")
    for column in VALUE_COLUMNS:
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("float64")
    return frame.sort_values("interval_start", ignore_index=True)
