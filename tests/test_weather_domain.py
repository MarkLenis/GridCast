from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from gridcast.domain.contract import day_intervals, local_day_bounds
from gridcast.domain.weather import POINTS, national, per_interval


def hours(first: str, count: int) -> pd.DatetimeIndex:
    return pd.date_range(first, periods=count, freq="1h", tz="UTC", name="valid_at")


def test_national_is_population_weighted() -> None:
    index = hours("2026-01-01", 2)
    points = {name: pd.DataFrame({"temperature": 0.0}, index=index) for name in POINTS}
    points["liege"]["temperature"] = 10.0
    weights = {name: weight for name, (_, _, weight) in POINTS.items()}
    result = national(points)
    assert result["temperature"].iloc[0] == pytest.approx(
        10 * weights["liege"] / sum(weights.values())
    )


def test_national_leaves_missing_points_out_of_the_weights() -> None:
    index = hours("2026-01-01", 2)
    points = {name: pd.DataFrame({"temperature": 5.0}, index=index) for name in POINTS}
    points["ghent"]["temperature"] = np.nan
    points["brussels"].iloc[1] = np.nan
    result = national(points)
    assert result["temperature"].tolist() == pytest.approx([5.0, 5.0])


def test_national_without_any_value_is_missing() -> None:
    index = hours("2026-01-01", 1)
    points = {"brussels": pd.DataFrame({"temperature": [np.nan]}, index=index)}
    assert national(points)["temperature"].isna().all()


def test_instantaneous_values_are_interpolated() -> None:
    hourly = pd.DataFrame({"temperature": [0.0, 4.0]}, index=hours("2026-01-01", 2))
    spread = per_interval(hourly)
    first = pd.Timestamp("2026-01-01", tz="UTC")
    assert spread.loc[first:, "temperature"].tolist() == [0.0, 1.0, 2.0, 3.0, 4.0]
    assert spread.loc[: first - pd.Timedelta(minutes=15), "temperature"].isna().all()


def test_hourly_means_cover_the_hour_before_the_stamp() -> None:
    hourly = pd.DataFrame({"solar": [100.0, 200.0]}, index=hours("2026-06-01 10:00", 2))
    spread = per_interval(hourly)["solar"]
    assert spread["2026-06-01 09:00":"2026-06-01 09:45"].tolist() == [100.0] * 4
    assert spread["2026-06-01 10:00":"2026-06-01 10:45"].tolist() == [200.0] * 4


def test_gaps_longer_than_an_hour_stay_missing() -> None:
    index = hours("2026-01-01", 4).delete([1, 2])
    hourly = pd.DataFrame({"temperature": [0.0, 3.0], "solar": [1.0, 2.0]}, index=index)
    spread = per_interval(hourly)
    assert spread.loc["2026-01-01 01:00":"2026-01-01 01:45", "temperature"].isna().all()
    assert spread.loc["2026-01-01 01:00":"2026-01-01 01:45", "solar"].isna().all()


def test_a_whole_day_is_covered() -> None:
    day = date(2026, 3, 29)  # spring DST switch
    start, end = local_day_bounds(day)
    stamps = pd.date_range(start, end, freq="1h", name="valid_at")
    spread = per_interval(pd.DataFrame({"temperature": 1.0, "solar": 1.0}, index=stamps))
    assert spread.reindex(list(day_intervals(day))).notna().all().all()
    assert len(day_intervals(day)) == 92
    assert spread.index[0] == start - timedelta(hours=1)
