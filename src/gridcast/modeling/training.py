"""Training sets, rolling-origin backtest and single-day forecasts."""

from datetime import date, timedelta

import pandas as pd

from gridcast.domain.contract import ForecastRun, QuantileForecast, check_forecast, local_date
from gridcast.domain.features import (
    FRESHEST_LAG,
    LOAD_FEATURES,
    WEEKDAY_LAGS,
    build_features,
    load_cutoff,
    naive_forecast,
)
from gridcast.domain.metrics import ACTUAL, COVERAGE_TARGET, P10, P50, P90
from gridcast.errors import InsufficientDataError
from gridcast.modeling.history import ELIA_COLUMNS, LOAD
from gridcast.modeling.model import QuantileModel, TrainConfig

DAYS_PER_YEAR = 365
DAYS_PER_WEEK = 7


def date_range(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def training_set(load: pd.Series, last_day: date, years: int) -> tuple[pd.DataFrame, pd.Series]:
    """Features and target for target days up to `last_day`, at most `years` back."""
    known = load.dropna()
    if known.empty:
        raise InsufficientDataError("no measured load")
    earliest = local_date(pd.Timestamp(known.index.min())) + timedelta(days=max(WEEKDAY_LAGS))
    first = max(earliest, last_day - timedelta(days=years * DAYS_PER_YEAR))
    if first > last_day:
        raise InsufficientDataError(f"no training days up to {last_day}")
    features = build_features(load, date_range(first, last_day))
    target = load.reindex(features.index)
    labelled = target.notna().to_numpy()
    return features[labelled], target[labelled]


def train(load: pd.Series, last_day: date, years: int, config: TrainConfig) -> QuantileModel:
    """Fit on all but the last `calibration_days`, then calibrate the interval on them."""
    features, target = training_set(load, last_day, years)
    split = ForecastRun(last_day - timedelta(days=config.calibration_days - 1)).intervals[0]
    fitted = pd.DatetimeIndex(features.index) < pd.Timestamp(split)
    if fitted.all() or not fitted.any():
        raise InsufficientDataError(f"cannot split {config.calibration_days} calibration days")
    model = QuantileModel.fit(features[fitted], target[fitted], config)
    model.calibrate(features[~fitted], target[~fitted], COVERAGE_TARGET)
    model.metadata.update(
        trained_from=local_date(pd.DatetimeIndex(features.index).min()), trained_through=last_day
    )
    return model


def results_frame(
    history: pd.DataFrame, features: pd.DataFrame, quantiles: pd.DataFrame
) -> pd.DataFrame:
    """Actual load, model quantiles and benchmarks per interval."""
    elia = history[list(ELIA_COLUMNS.values())].reindex(features.index)
    actual = history[LOAD].reindex(features.index).rename(ACTUAL)
    return pd.concat([actual, quantiles, naive_forecast(features), elia], axis=1)


def backtest(
    history: pd.DataFrame, *, end: date, weeks: int, years: int, config: TrainConfig
) -> pd.DataFrame:
    """Rolling origin: retrain before each week, then forecast its days one by one.

    The model for a week is trained only on load known at the first run of
    that week, so the last hours of D-2 are not labels yet; each day's
    features follow that day's own cutoff.
    """
    load = history[LOAD]
    first = end - timedelta(days=DAYS_PER_WEEK * weeks - 1)
    parts = []
    for week in range(weeks):
        start = first + timedelta(days=DAYS_PER_WEEK * week)
        days = date_range(start, start + timedelta(days=DAYS_PER_WEEK - 1))
        known = load[pd.DatetimeIndex(load.index) < pd.Timestamp(load_cutoff(start))]
        model = train(known, start - timedelta(days=FRESHEST_LAG), years, config)
        features = build_features(load, days)
        parts.append(results_frame(history, features, model.predict(features)))
    return pd.concat(parts)


def to_quantile_forecasts(quantiles: pd.DataFrame) -> list[QuantileForecast]:
    return [
        QuantileForecast(interval_start=start, p10=row[P10], p50=row[P50], p90=row[P90])
        for start, row in quantiles.iterrows()
    ]


def forecast_day(model: QuantileModel, load: pd.Series, target_day: date) -> list[QuantileForecast]:
    """Forecast one target day under the contract; refuses when the lags are missing."""
    features = build_features(load, [target_day])
    used = [name for name in LOAD_FEATURES if name in model.features]
    if empty := [name for name in used if features[name].isna().all()]:
        raise InsufficientDataError(f"no data for {empty} on {target_day}")
    rows = to_quantile_forecasts(model.predict(features))
    check_forecast(ForecastRun(target_day), rows)
    return rows
