"""Forecast scoring: MAE, skill score, interval coverage and pinball loss, by slice.

A results frame is indexed by UTC interval start and holds the actual load,
the model quantiles and the benchmarks, all in MW (see the column names below).
"""

import numpy as np
import pandas as pd

from gridcast.domain.calendar import DayType, day_type, is_christmas_break
from gridcast.domain.contract import QUANTILES, TIMEZONE

ACTUAL = "actual"
P10, P50, P90 = "p10", "p50", "p90"
QUANTILE_COLUMNS = dict(zip(QUANTILES, (P10, P50, P90), strict=True))
NAIVE = "naive"
ELIA_WEEK_AHEAD = "elia_week_ahead"
ELIA_DAY_AHEAD = "elia_day_ahead"
ELIA_DAY_AHEAD_P10 = "elia_day_ahead_p10"
ELIA_DAY_AHEAD_P90 = "elia_day_ahead_p90"
BENCHMARKS = (NAIVE, ELIA_WEEK_AHEAD, ELIA_DAY_AHEAD)
MODEL = "model"

PEAK_HOURS = range(17, 20)  # local evening peak, when charging is shifted away
SEASONS = {
    "winter": (12, 1, 2),
    "spring": (3, 4, 5),
    "summer": (6, 7, 8),
    "autumn": (9, 10, 11),
}
COVERAGE_TARGET = 0.8


def mae(actual: pd.Series, forecast: pd.Series) -> float:
    return float(np.mean(np.abs(actual - forecast)))


def mape(actual: pd.Series, forecast: pd.Series) -> float:
    return float(np.mean(np.abs(actual - forecast) / actual))


def pinball(actual: pd.Series, forecast: pd.Series, quantile: float) -> float:
    diff = actual - forecast
    return float(np.mean(np.maximum(quantile * diff, (quantile - 1) * diff)))


def coverage(actual: pd.Series, low: pd.Series, high: pd.Series) -> float:
    return float(np.mean((actual >= low) & (actual <= high)))


def skill_score(mae_model: float, mae_reference: float) -> float:
    """1 - MAE model / MAE reference: above zero means better than the reference."""
    return 1.0 - mae_model / mae_reference


def local_days(index: pd.DatetimeIndex) -> pd.Index:
    return pd.Index(index.tz_convert(TIMEZONE).date, name="day")


def slice_masks(results: pd.DataFrame) -> dict[str, np.ndarray]:
    index = pd.DatetimeIndex(results.index)
    days = local_days(index)
    types = np.array([day_type(d) for d in days])
    masks = {"all": np.ones(len(results), dtype=bool)}
    masks.update({t.value: types == t for t in DayType})
    masks["christmas"] = np.array([is_christmas_break(d) for d in days])
    masks["peak"] = np.isin(index.tz_convert(TIMEZONE).hour, list(PEAK_HOURS))
    months = np.array([d.month for d in days])
    masks.update({season: np.isin(months, list(m)) for season, m in SEASONS.items()})
    return masks


def _scores(rows: pd.DataFrame) -> dict[str, float]:
    actual = rows[ACTUAL]
    scores = {
        "intervals": float(len(rows)),
        f"mae_{MODEL}": mae(actual, rows[P50]),
        f"mape_{MODEL}": mape(actual, rows[P50]),
        f"coverage_{MODEL}": coverage(actual, rows[P10], rows[P90]),
        f"pinball_{MODEL}": float(
            np.mean([pinball(actual, rows[col], q) for q, col in QUANTILE_COLUMNS.items()])
        ),
    }
    for name in BENCHMARKS:
        known = rows[rows[name].notna()]
        if known.empty:
            continue
        reference = mae(known[ACTUAL], known[name])
        scores[f"mae_{name}"] = reference
        scores[f"skill_{name}"] = skill_score(mae(known[ACTUAL], known[P50]), reference)
    banded = rows[[ELIA_DAY_AHEAD_P10, ELIA_DAY_AHEAD_P90]].notna().all(axis=1)
    if banded.any():
        known = rows[banded]
        scores[f"coverage_{ELIA_DAY_AHEAD}"] = coverage(
            known[ACTUAL], known[ELIA_DAY_AHEAD_P10], known[ELIA_DAY_AHEAD_P90]
        )
    return scores


def scorable(results: pd.DataFrame) -> pd.DataFrame:
    """Rows with an actual value, all model quantiles and the naive benchmark."""
    return results.dropna(subset=[ACTUAL, P10, P50, P90, NAIVE])


def score_slices(results: pd.DataFrame) -> pd.DataFrame:
    """One row of scores per non-empty slice: all, day types, christmas, peak, seasons."""
    rows = scorable(results)
    table = {name: _scores(rows[mask]) for name, mask in slice_masks(rows).items() if mask.any()}
    return pd.DataFrame.from_dict(table, orient="index")


def monthly_scores(results: pd.DataFrame) -> pd.DataFrame:
    """Scores per local calendar month (YYYY-MM), to see where in the year a model is weak."""
    rows = scorable(results)
    months = pd.Index([f"{d:%Y-%m}" for d in local_days(pd.DatetimeIndex(rows.index))])
    table = {month: _scores(group) for month, group in rows.groupby(months)}
    return pd.DataFrame.from_dict(table, orient="index")


def daily_mae(results: pd.DataFrame) -> pd.DataFrame:
    """MAE per local day for the model and each benchmark, with the day type."""
    rows = scorable(results)
    errors = pd.DataFrame(
        {
            name: (rows[column] - rows[ACTUAL]).abs()
            for name, column in {MODEL: P50, **{b: b for b in BENCHMARKS}}.items()
        }
    )
    daily = errors.groupby(local_days(pd.DatetimeIndex(rows.index))).mean()
    daily.insert(0, "day_type", [day_type(d).value for d in daily.index])
    return daily
