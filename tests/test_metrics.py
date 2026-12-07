from datetime import date

import numpy as np
import pandas as pd
import pytest

from gridcast.domain.metrics import (
    ACTUAL,
    ELIA_DAY_AHEAD,
    ELIA_DAY_AHEAD_P10,
    ELIA_WEEK_AHEAD,
    NAIVE,
    coverage,
    daily_mae,
    mae,
    mape,
    monthly_scores,
    pinball,
    score_slices,
    skill_score,
)
from tests.synthetic import results_for

ACTUALS = pd.Series([100.0, 200.0, 300.0, 400.0])


def test_point_metrics() -> None:
    forecast = pd.Series([110.0, 190.0, 300.0, 440.0])
    assert mae(ACTUALS, forecast) == pytest.approx(15.0)
    assert mape(ACTUALS, forecast) == pytest.approx((0.1 + 0.05 + 0 + 0.1) / 4)
    assert skill_score(15.0, 30.0) == pytest.approx(0.5)
    assert skill_score(30.0, 30.0) == 0.0


def test_pinball_penalises_by_side() -> None:
    under = pd.Series([90.0, 190.0, 290.0, 390.0])  # forecast below actual by 10
    assert pinball(ACTUALS, under, 0.9) == pytest.approx(9.0)
    assert pinball(ACTUALS, under, 0.1) == pytest.approx(1.0)
    assert pinball(ACTUALS, ACTUALS, 0.5) == 0.0


def test_coverage_is_inclusive() -> None:
    assert coverage(ACTUALS, ACTUALS - 1, ACTUALS + 1) == 1.0
    assert coverage(ACTUALS, ACTUALS, ACTUALS) == 1.0
    low = pd.Series([101.0, 0.0, 0.0, 0.0])
    assert coverage(ACTUALS, low, ACTUALS + 1) == 0.75


DAYS = [date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 28)]


def test_score_slices() -> None:
    scores = score_slices(results_for(DAYS))
    assert set(scores.index) == {
        "all",
        "workday",
        "weekend",
        "holiday",
        "christmas",
        "peak",
        "winter",
    }
    overall = scores.loc["all"]
    assert overall["intervals"] == 4 * 96
    assert overall["mae_model"] == pytest.approx(10.0)
    assert overall["skill_naive"] == pytest.approx(0.75)
    assert overall["skill_elia_week_ahead"] == pytest.approx(0.5)
    assert overall["skill_elia_day_ahead"] == pytest.approx(0.0)
    assert overall["coverage_model"] == 1.0
    assert overall["coverage_elia_day_ahead"] == 0.0
    assert scores.loc["holiday", "intervals"] == 96
    assert scores.loc["peak", "intervals"] == 4 * 12


def test_score_slices_without_elia() -> None:
    results = results_for(DAYS)
    results[[ELIA_WEEK_AHEAD, ELIA_DAY_AHEAD, ELIA_DAY_AHEAD_P10]] = np.nan
    overall = score_slices(results).loc["all"]
    assert "skill_elia_week_ahead" not in overall or np.isnan(overall["skill_elia_week_ahead"])
    assert "coverage_elia_day_ahead" not in overall or np.isnan(overall["coverage_elia_day_ahead"])
    assert overall["skill_naive"] == pytest.approx(0.75)


def test_rows_without_actual_are_not_scored() -> None:
    results = results_for(DAYS)
    results.loc[results.index[:96], ACTUAL] = np.nan
    assert score_slices(results).loc["all", "intervals"] == 3 * 96


def test_daily_mae() -> None:
    daily = daily_mae(results_for(DAYS))
    assert list(daily.index) == DAYS
    assert list(daily["day_type"]) == ["workday", "holiday", "weekend", "workday"]
    assert daily["model"].tolist() == pytest.approx([10.0] * 4)
    assert daily[NAIVE].tolist() == pytest.approx([40.0] * 4)


def test_season_slices() -> None:
    days = [date(2026, 1, 5), date(2026, 4, 6), date(2026, 7, 6), date(2026, 10, 5)]
    scores = score_slices(results_for(days))
    for season in ("winter", "spring", "summer", "autumn"):
        assert scores.loc[season, "intervals"] == 96


def test_monthly_scores() -> None:
    monthly = monthly_scores(results_for([*DAYS, date(2027, 1, 4)]))
    assert list(monthly.index) == ["2026-12", "2027-01"]
    assert monthly["intervals"].tolist() == [4 * 96, 96]
    assert monthly["mae_model"].tolist() == pytest.approx([10.0, 10.0])
    assert monthly["skill_naive"].tolist() == pytest.approx([0.75, 0.75])
