from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from gridcast.domain.calendar import is_bridge_day, is_christmas_break, is_holiday
from gridcast.domain.contract import ForecastRun, day_intervals
from gridcast.domain.features import (
    CALENDAR_FEATURES,
    EXTRA_CALENDAR_FEATURES,
    FEATURE_SETS,
    LOAD_FEATURES,
    V1_LOAD_FEATURES,
    build_features,
    load_cutoff,
    naive_forecast,
    reference_days,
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
    assert list(features.columns) == list(
        CALENDAR_FEATURES + EXTRA_CALENDAR_FEATURES + LOAD_FEATURES
    )


def test_lags_use_same_local_slot() -> None:
    row = build_features(encoded_load(), [TARGET]).iloc[37]
    assert row["slot"] == 37
    assert row["load_d2"] == code(TARGET - timedelta(2)) * 1000 + 37
    assert row["load_d7"] == code(TARGET - timedelta(7)) * 1000 + 37
    weekly = [code(TARGET - timedelta(k)) * 1000 + 37 for k in (7, 14, 21, 28)]
    assert row["load_weekday_mean"] == pytest.approx(np.mean(weekly))
    assert row["level_d2"] == pytest.approx(code(TARGET - timedelta(2)) * 1000 + 43.5)  # 0..87
    assert row["load_d3"] == code(TARGET - timedelta(3)) * 1000 + 37
    assert row["trend_d2_d9"] == pytest.approx(7 * 1000)  # D-2 minus D-9, both before 22:00


def test_calendar_columns() -> None:
    features = build_features(encoded_load(), [date(2026, 12, 21), date(2026, 12, 25)])
    monday, christmas = features.iloc[0], features.iloc[-1]
    assert (monday["weekday"], monday["christmas"], monday["holiday"]) == (0, 1, 0)
    assert (christmas["weekday"], christmas["holiday"]) == (4, 1)
    assert christmas["day_of_year"] == 359


def test_load_cutoff_is_before_contract_cutoff() -> None:
    assert load_cutoff(TARGET) == datetime(2026, 12, 6, 21, tzinfo=UTC)  # 22:00 Brussels
    assert load_cutoff(date(2026, 7, 2)) == datetime(2026, 6, 30, 20, tzinfo=UTC)
    assert load_cutoff(TARGET) < ForecastRun(TARGET).data_cutoff


def test_late_hours_of_freshest_day_are_not_used() -> None:
    features = build_features(encoded_load(), [TARGET])
    late = features["slot"] >= 88
    assert features.loc[late, "load_d2"].isna().all()
    assert features.loc[~late, "load_d2"].notna().all()
    assert features.loc[late, "load_d7"].notna().all()


def test_future_values_do_not_change_features() -> None:
    """Corrupt everything from each day's load cutoff onwards: its rows stay the same."""
    load = encoded_load()
    week = [TARGET + timedelta(days=i) for i in range(7)]
    together = build_features(load, week)
    for day in week:
        cutoff = pd.Timestamp(load_cutoff(day))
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
    assert list(missing) == [8, 9, 10, 11, *range(88, 96)]  # no 02:00-03:00 that day


def test_autumn_dst_repeated_hour_is_averaged() -> None:
    load = encoded_load()
    load[load.index.isin(day_intervals(AUTUMN_DST)[8:12])] += 100  # first 02:00-03:00
    features = build_features(load, [AUTUMN_DST + timedelta(days=2)])
    assert features.iloc[8]["load_d2"] == code(AUTUMN_DST) * 1000 + 8 + 50


def test_short_history_gives_partial_or_missing_lags() -> None:
    features = build_features(encoded_load(first=TARGET - timedelta(days=10)), [TARGET])
    pd.testing.assert_series_equal(  # only D-7 of the four weekly lags exists
        features["load_weekday_mean"], features["load_d7"], check_names=False
    )
    shorter = build_features(encoded_load(first=TARGET - timedelta(days=5)), [TARGET])
    assert shorter[["load_d7", "load_weekday_mean", "level_d7"]].isna().all().all()
    assert shorter["level_d2"].notna().all()


def test_naive_is_week_ago_lag() -> None:
    features = build_features(encoded_load(), [TARGET])
    naive = naive_forecast(features)
    assert naive.name == "naive"
    pd.testing.assert_series_equal(naive, features["load_d7"], check_names=False)


def test_feature_sets_are_known_columns() -> None:
    known = set(CALENDAR_FEATURES + EXTRA_CALENDAR_FEATURES + LOAD_FEATURES)
    assert all(set(columns) <= known for columns in FEATURE_SETS.values())
    assert "weekday" not in FEATURE_SETS["no-weekday"]


def test_day_of_year_on_a_circle() -> None:
    features = build_features(encoded_load(), [date(2026, 12, 31), date(2026, 1, 1)])
    new_year = rows_of(features, date(2026, 1, 1)).iloc[0]
    old_year = rows_of(features, date(2026, 12, 31)).iloc[0]
    assert new_year["doy_sin"] ** 2 + new_year["doy_cos"] ** 2 == pytest.approx(1)
    assert abs(new_year["doy_sin"] - old_year["doy_sin"]) < 0.03
    assert abs(new_year["day_of_year"] - old_year["day_of_year"]) == 364


def test_v1_keeps_its_features() -> None:
    assert FEATURE_SETS["v1"] == CALENDAR_FEATURES + V1_LOAD_FEATURES
    assert not any(name.startswith("ref_") for name in FEATURE_SETS["v1"])


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        # ordinary Tuesday: the last four Tuesdays
        (TARGET, [date(2026, 12, 1), date(2026, 11, 24), date(2026, 11, 17), date(2026, 11, 10)]),
        # a week after Armistice Day: the holiday is skipped
        (
            date(2026, 11, 18),
            [date(2026, 11, 4), date(2026, 10, 28), date(2026, 10, 21), date(2026, 10, 14)],
        ),
        # Armistice Day: whole Sundays before it, All Saints' Day skipped
        (
            date(2026, 11, 11),
            [date(2026, 11, 8), date(2026, 10, 25), date(2026, 10, 18), date(2026, 10, 11)],
        ),
        # Christmas Day: recent ordinary Sundays
        (
            date(2026, 12, 25),
            [date(2026, 12, 20), date(2026, 12, 13), date(2026, 12, 6), date(2026, 11, 29)],
        ),
        # second Monday of the break: earlier Mondays, break days included
        (
            date(2026, 12, 28),
            [date(2026, 12, 21), date(2026, 12, 14), date(2026, 12, 7), date(2026, 11, 30)],
        ),
        # New Year's Day falls on Friday: Sundays outside the break
        (
            date(2027, 1, 1),
            [date(2026, 12, 20), date(2026, 12, 13), date(2026, 12, 6), date(2026, 11, 29)],
        ),
        # the Monday after the break: ordinary Mondays before it
        (
            date(2027, 1, 4),
            [date(2026, 12, 14), date(2026, 12, 7), date(2026, 11, 30), date(2026, 11, 23)],
        ),
    ],
)
def test_reference_days(day: date, expected: list[date]) -> None:
    assert reference_days(day) == expected


@pytest.mark.parametrize("day", [date(2026, 5, 14), date(2026, 6, 2), date(2026, 8, 17)])
def test_ordinary_references_are_whole_known_ordinary_days(day: date) -> None:
    references = reference_days(day)
    assert len(references) == 4
    assert all((day - ref).days >= 3 for ref in references)
    special = (is_holiday, is_bridge_day, is_christmas_break)
    assert not any(check(ref) for ref in references for check in special)


def test_reference_features() -> None:
    row = build_features(encoded_load(), [TARGET]).iloc[37]
    codes = [code(ref) for ref in reference_days(TARGET)]
    assert row["ref_d7"] == codes[0] * 1000 + 37
    assert row["ref_mean"] == pytest.approx(np.mean(codes) * 1000 + 37)
    assert row["ref_level"] == pytest.approx(np.mean(codes) * 1000 + 47.5)  # slots 0..95


def test_no_target_days() -> None:
    with pytest.raises(ValueError, match="no target days"):
        build_features(encoded_load(), [])
