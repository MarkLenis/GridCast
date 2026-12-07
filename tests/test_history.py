from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gridcast.data.frames import FIELDS
from gridcast.domain.metrics import ELIA_DAY_AHEAD, ELIA_WEEK_AHEAD
from gridcast.errors import InsufficientDataError
from gridcast.modeling.history import (
    LOAD,
    file_digest,
    last_complete_day,
    prepare_history,
    read_history,
)
from tests.synthetic import synthetic_raw

FIRST = date(2026, 3, 27)


def test_prepare_history_sorts_dedupes_and_renames() -> None:
    raw = synthetic_raw(FIRST, 4)
    shuffled = pd.concat([raw.iloc[::-1], raw.iloc[[0]].assign(totalload=1.0)])
    history = prepare_history(shuffled.assign(mostrecentforecast=0.0))
    assert history.index.is_monotonic_increasing
    assert history.index.is_unique
    assert len(history) == 4 * 96 - 4  # spring DST on 2026-03-29
    assert pd.DatetimeIndex(history.index).tz is not None
    assert list(history.columns) == [
        LOAD,
        ELIA_WEEK_AHEAD,
        ELIA_DAY_AHEAD,
        "elia_day_ahead_p10",
        "elia_day_ahead_p90",
    ]
    assert history[LOAD].iloc[0] == 1.0  # last duplicate wins


def test_prepare_history_requires_columns() -> None:
    with pytest.raises(InsufficientDataError, match="week_ahead_p50"):
        prepare_history(synthetic_raw(FIRST, 1).drop(columns="weekaheadforecast"))


def test_database_layout_reads_like_ods001() -> None:
    raw = synthetic_raw(FIRST, 2)
    database = raw.rename(columns=FIELDS)  # interval_start, load_mw, day_ahead_p50, ...
    assert "interval_start" in database.columns
    pd.testing.assert_frame_equal(prepare_history(database), prepare_history(raw))


@pytest.mark.parametrize("separator", [",", ";"])
def test_read_csv(tmp_path: Path, separator: str) -> None:
    raw = synthetic_raw(FIRST, 2)
    path = tmp_path / "ods001.csv"
    raw.to_csv(path, sep=separator, index=False)
    history = read_history(path)
    assert len(history) == 2 * 96
    assert history[LOAD].to_numpy() == pytest.approx(raw["totalload"].to_numpy())


def test_read_parquet_and_digest(tmp_path: Path) -> None:
    path = tmp_path / "ods001.parquet"
    synthetic_raw(FIRST, 2).to_parquet(path)
    assert len(read_history(path)) == 2 * 96
    assert len(file_digest(path)) == 64


def test_last_complete_day() -> None:
    history = prepare_history(synthetic_raw(FIRST, 5))
    load = history[LOAD].copy()
    assert last_complete_day(load) == date(2026, 3, 31)
    load.iloc[-1] = np.nan
    assert last_complete_day(load) == date(2026, 3, 30)
    assert last_complete_day(load.iloc[:-100]) == date(2026, 3, 29)  # 92 intervals


def test_last_complete_day_errors() -> None:
    load = prepare_history(synthetic_raw(FIRST, 1))[LOAD]
    with pytest.raises(InsufficientDataError, match="no measured load"):
        last_complete_day(load * np.nan)
    with pytest.raises(InsufficientDataError, match="no complete day"):
        last_complete_day(load.iloc[:10])
