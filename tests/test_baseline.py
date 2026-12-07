from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from gridcast.data.baseline import naive_forecast, shift_local
from gridcast.domain.contract import INTERVAL, ForecastRun, check_forecast
from gridcast.errors import InsufficientDataError


def synthetic_load(start: datetime, end: datetime) -> pd.Series:
    """Weekly pattern with noise; value depends on local weekday and time of day."""
    index = pd.date_range(start, end, freq=INTERVAL, inclusive="left", tz=UTC)
    local = index.tz_convert("Europe/Brussels")
    base = 9000 + 1500 * np.sin(2 * np.pi * (local.hour * 60 + local.minute) / 1440)
    weekend = np.where(local.day_of_week >= 5, -800.0, 0.0)
    noise = np.random.default_rng(0).normal(0, 100, len(index))
    return pd.Series(base + weekend + noise, index=index)


RUN = ForecastRun(date(2026, 12, 9))
LOAD = synthetic_load(datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 12, 10, tzinfo=UTC))


def test_shift_local_keeps_wall_clock_across_dst() -> None:
    after_switch = datetime(2026, 10, 26, 12, tzinfo=UTC)  # 13:00 CET
    assert shift_local(after_switch, 7) == datetime(2026, 10, 19, 11, tzinfo=UTC)  # 13:00 CEST


def test_p50_is_last_week_and_band_is_ordered() -> None:
    rows = naive_forecast(RUN, LOAD, band_days=28)
    check_forecast(RUN, rows)
    first = rows[0]
    assert first.p50 == LOAD[first.interval_start - timedelta(days=7)]
    assert all(row.p10 < row.p50 < row.p90 for row in rows)


def test_future_values_do_not_change_the_forecast() -> None:
    poisoned = LOAD.copy()
    poisoned[poisoned.index >= RUN.data_cutoff] = 1e9
    assert naive_forecast(RUN, poisoned, 28) == naive_forecast(RUN, LOAD, 28)


def test_falls_back_to_two_weeks_earlier() -> None:
    week_ago = [shift_local(t, 7) for t in RUN.intervals[:4]]
    holed = LOAD.drop(index=pd.DatetimeIndex(week_ago))
    rows = naive_forecast(RUN, holed, 28)
    assert rows[0].p50 == LOAD[shift_local(RUN.intervals[0], 14)]


def test_missing_history_is_named() -> None:
    with pytest.raises(InsufficientDataError, match="96 intervals"):
        naive_forecast(RUN, LOAD[LOAD.index < RUN.data_cutoff - timedelta(days=30)], 28)


def test_short_history_gives_zero_width_band() -> None:
    recent = LOAD[LOAD.index >= RUN.data_cutoff - timedelta(days=7, hours=12)]
    rows = naive_forecast(RUN, recent, 28)
    assert all(row.p10 == row.p50 == row.p90 for row in rows)


@pytest.mark.parametrize(("day", "count"), [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)])
def test_dst_target_days(day: date, count: int) -> None:
    run = ForecastRun(day)
    load = synthetic_load(datetime(2026, 2, 1, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC))
    rows = naive_forecast(run, load, 28)
    check_forecast(run, rows)
    assert len(rows) == count
