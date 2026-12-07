from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from gridcast.domain.contract import ForecastRun, day_intervals
from gridcast.domain.features import (
    CALENDAR_FEATURES,
    FEATURE_SETS,
    LOAD_FEATURES,
    build_features,
    naive_forecast,
    slot_of,
)

FIRST = date(2026, 1, 1)
TARGET = date(2026, 12, 8)
SPRING_DST = date(2026, 3, 29)
AUTUMN_DST = date(2026, 10, 25)


def code(day: date) -> int:
    return (day - FIRST).days


def encoded_load(first: date = FIRST, last: date = date(2026, 12, 31)) -> pd.Series:
    """Load whose value encodes its local day and slot: day code * 1000 + slot."""
    starts = [
        t for d in range((last - first).days + 1) for t in day_intervals(first + timedelta(d))
    ]
    index = pd.DatetimeIndex(starts)
    days = index.tz_convert("Europe/Brussels").date
    values = [code(d) * 1000 + s for d, s in zip(days, slot_of(index), strict=True)]
    return pd.Series(values, index=index, dtype=float)


def rows_of(features: pd.DataFrame, day: date) -> pd.DataFrame:
    return features.loc[list(day_intervals(day))]


@pytest.mark.parametrize(("day", "count"), [(TARGET, 96), (SPRING_DST, 92), (AUTUMN_DST, 100)])
def test_one_row_per_interval(day: date, count: int) -> None:
    features = build_features(encoded_load(), [day])
    assert len(features) == count
    assert list(features.index) == list(day_intervals(day))
    assert list(features.columns) == list(CALENDAR_FEATURES + LOAD_FEATURES)


def test_lags_use_same_local_slot() -> None:
    row = build_features(encoded_load(), [TARGET]).iloc[37]
    assert row["slot"] == 37
    assert row["load_d2"] == code(TARGET - timedelta(2)) * 1000 + 37
    assert row["load_d7"] == code(TARGET - timedelta(7)) * 1000 + 37
    weekly = [code(TARGET - timedelta(k)) * 1000 + 37 for k in (7, 14, 21, 28)]
    assert row["load_weekday_mean"] == pytest.approx(np.mean(weekly))
    assert row["level_d2"] == pytest.approx(code(TARGET - timedelta(2)) * 1000 + 47.5)


def test_calendar_columns() -> None:
    features = build_features(encoded_load(), [date(2026, 12, 21), date(2026, 12, 25)])
    monday, christmas = features.iloc[0], features.iloc[-1]
    assert (monday["weekday"], monday["christmas"], monday["holiday"]) == (0, 1, 0)
    assert (christmas["weekday"], christmas["holiday"]) == (4, 1)
    assert christmas["day_of_year"] == 359


def test_future_values_do_not_change_features() -> None:
    """Corrupt everything from each run's cutoff onwards: that day's rows stay the same."""
    load = encoded_load()
    week = [TARGET + timedelta(days=i) for i in range(7)]
    together = build_features(load, week)
    for day in week:
        cutoff = pd.Timestamp(ForecastRun(day).data_cutoff)
        corrupted = load.where(load.index < cutoff, 1e9)
        alone = build_features(corrupted, [day])
        pd.testing.assert_frame_equal(alone, rows_of(together, day))


def test_issue_day_is_not_used() -> None:
    load = encoded_load()
    issue_day = TARGET - timedelta(days=1)
    features = build_features(load, [TARGET])
    assert not np.isin(features[list(LOAD_FEATURES)].to_numpy() // 1000, [code(issue_day)]).any()


def test_lag_from_spring_dst_day_is_missing_for_skipped_hour() -> None:
    features = build_features(encoded_load(), [SPRING_DST + timedelta(days=2)])
    missing = features.loc[features["load_d2"].isna(), "slot"]
    assert list(missing) == [8, 9, 10, 11]  # 02:00-03:00 local did not exist


def test_autumn_dst_repeated_hour_is_averaged() -> None:
    load = encoded_load()
    load[load.index.isin(day_intervals(AUTUMN_DST)[8:12])] += 100  # first 02:00-03:00
    features = build_features(load, [AUTUMN_DST + timedelta(days=2)])
    assert features.iloc[8]["load_d2"] == code(AUTUMN_DST) * 1000 + 8 + 50


def test_missing_history_gives_nan_lags() -> None:
    features = build_features(encoded_load(first=TARGET - timedelta(days=10)), [TARGET])
    assert features["load_d2"].notna().all()
    assert features["load_weekday_mean"].notna().all()  # D-7 only
    assert features["level_d7"].notna().all()


def test_naive_is_week_ago_lag() -> None:
    features = build_features(encoded_load(), [TARGET])
    naive = naive_forecast(features)
    assert naive.name == "naive"
    pd.testing.assert_series_equal(naive, features["load_d7"], check_names=False)


def test_feature_sets_are_known_columns() -> None:
    known = set(CALENDAR_FEATURES + LOAD_FEATURES)
    assert all(set(columns) <= known for columns in FEATURE_SETS.values())
    assert "weekday" not in FEATURE_SETS["no-weekday"]


def test_no_target_days() -> None:
    with pytest.raises(ValueError, match="no target days"):
        build_features(encoded_load(), [])
