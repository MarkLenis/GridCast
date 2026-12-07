from datetime import date, timedelta

import pandas as pd
import pytest

from gridcast.data.frames import COLUMNS, load_frame
from gridcast.data.validation import complete_days, longest_gap, validate_load
from gridcast.errors import DataValidationError
from gridcast.settings import Settings
from tests.conftest import elia_records

SETTINGS = Settings()


@pytest.fixture
def frame() -> pd.DataFrame:
    return load_frame(elia_records("ods001_2026-11-23_2026-12-07"))


def test_recorded_history_is_valid(frame: pd.DataFrame) -> None:
    validated = validate_load(frame, SETTINGS)
    assert list(validated.columns) == list(COLUMNS)
    days = complete_days(validated)
    assert days[0] == date(2026, 11, 23)
    assert days[-1] == date(2026, 12, 6)  # 7 December was measured only up to 10:00 local
    assert len(days) == 14


def test_recorded_near_real_time_window_is_valid() -> None:
    frame = validate_load(load_frame(elia_records("ods002_2026-12-07")), SETTINGS)
    assert len(frame) == 7 * 96
    assert frame["load_mw"].notna().sum() == 80
    assert complete_days(frame) == []


@pytest.mark.parametrize(
    ("name", "day", "intervals"),
    [("ods001_dst_spring", date(2026, 3, 29), 92), ("ods001_dst_autumn", date(2026, 10, 25), 100)],
)
def test_dst_days_are_complete(name: str, day: date, intervals: int) -> None:
    frame = validate_load(load_frame(elia_records(name)), SETTINGS)
    local_days = frame["interval_start"].dt.tz_convert("Europe/Brussels").dt.date
    assert (local_days == day).sum() == intervals
    assert day in complete_days(frame)


def _broken(frame: pd.DataFrame, how: str) -> pd.DataFrame:
    frame = frame.copy()
    if how == "duplicate":
        return pd.concat([frame, frame.iloc[[10]]]).sort_values("interval_start")
    if how == "gap":
        return frame.drop(index=[100]).reset_index(drop=True)
    if how == "long_null_run":
        frame.loc[100:108, "load_mw"] = None
    if how == "out_of_range":
        frame.loc[5, "load_mw"] = 50.0
    if how == "resolution":
        frame.loc[5, "resolution"] = "PT60M"
    if how == "off_grid":
        shifted = frame["interval_start"] + timedelta(minutes=1)
        frame["interval_start"] = frame["interval_start"].where(frame.index != 5, shifted)
    if how == "band":
        frame.loc[5, "day_ahead_p10"] = float(frame["day_ahead_p90"].iloc[5]) + 1
    if how == "extra_column":
        frame["unexpected"] = 1.0
    return frame


@pytest.mark.parametrize(
    "how",
    [
        "duplicate",
        "gap",
        "long_null_run",
        "out_of_range",
        "resolution",
        "off_grid",
        "band",
        "extra_column",
    ],
)
def test_broken_slices_are_rejected(frame: pd.DataFrame, how: str) -> None:
    with pytest.raises(DataValidationError):
        validate_load(_broken(frame, how), SETTINGS)


def test_short_hole_is_allowed_but_day_is_incomplete(frame: pd.DataFrame) -> None:
    # Elia history has such holes, e.g. four intervals on 2021-10-31.
    frame.loc[100:103, "load_mw"] = None
    validated = validate_load(frame, SETTINGS)
    assert longest_gap(validated) == 4
    assert date(2026, 11, 24) not in complete_days(validated)


def test_empty_slice_is_rejected() -> None:
    with pytest.raises(DataValidationError, match="empty"):
        validate_load(load_frame([]), SETTINGS)


def test_missing_fields_become_null() -> None:
    frame = load_frame([{"datetime": "2026-12-07T00:00:00+00:00", "measured": 9000.0}])
    assert frame.loc[0, "load_mw"] == 9000.0
    assert pd.isna(frame.loc[0, "week_ahead_p50"])
    assert longest_gap(frame.assign(load_mw=None)) == 0
