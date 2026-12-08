"""Training sets, rolling-origin backtest and single-day forecasts."""

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta

import pandas as pd

from gridcast.domain.contract import ForecastRun, QuantileForecast, check_forecast, local_date
from gridcast.domain.features import (
    FRESHEST_LAG,
    LOAD_FEATURES,
    WEATHER_FEATURES,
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


def training_set(
    load: pd.Series, last_day: date, years: int, weather: pd.DataFrame | None = None
) -> tuple[pd.DataFrame, pd.Series]:
    """Features and target for target days up to `last_day`, at most `years` back."""
    known = load.dropna()
    if known.empty:
        raise InsufficientDataError("no measured load")
    earliest = local_date(pd.Timestamp(known.index.min())) + timedelta(days=max(WEEKDAY_LAGS))
    first = max(earliest, last_day - timedelta(days=years * DAYS_PER_YEAR))
    if first > last_day:
        raise InsufficientDataError(f"no training days up to {last_day}")
    features = build_features(load, date_range(first, last_day), weather)
    target = load.reindex(features.index)
    labelled = target.notna().to_numpy()
    return features[labelled], target[labelled]


def train(
    load: pd.Series,
    last_day: date,
    years: int,
    config: TrainConfig,
    weather: pd.DataFrame | None = None,
) -> QuantileModel:
    """Fit on all but the last `calibration_days`, then calibrate the interval on them.

    With `config.refit` the boosters are then fitted again on all days, keeping the margin.
    """
    features, target = training_set(load, last_day, years, weather)
    split = ForecastRun(last_day - timedelta(days=config.calibration_days - 1)).intervals[0]
    fitted = pd.DatetimeIndex(features.index) < pd.Timestamp(split)
    if fitted.all() or not fitted.any():
        raise InsufficientDataError(f"cannot split {config.calibration_days} calibration days")
    model = QuantileModel.fit(features[fitted], target[fitted], config)
    model.calibrate(features[~fitted], target[~fitted], COVERAGE_TARGET)
    if config.refit:
        margin = model.margin
        model = QuantileModel.fit(features, target, config)
        model.margin = margin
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


_history: pd.DataFrame | None = None  # set in each backtest worker process
_weather: pd.DataFrame | None = None


def _set_inputs(history: pd.DataFrame, weather: pd.DataFrame | None) -> None:
    global _history, _weather
    _history, _weather = history, weather


def backtest_block(
    history: pd.DataFrame,
    start: date,
    days: int,
    years: int,
    config: TrainConfig,
    weather: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Train once for the run of `start`, then forecast `days` days from `start`.

    The model is trained only on load known at that first run, so the last
    hours of D-2 are not labels yet; each day's features follow its own cutoff.
    """
    load = history[LOAD]
    known = load[pd.DatetimeIndex(load.index) < pd.Timestamp(load_cutoff(start))]
    model = train(known, start - timedelta(days=FRESHEST_LAG), years, config, weather)
    features = build_features(load, date_range(start, start + timedelta(days=days - 1)), weather)
    return results_frame(history, features, model.predict(features))


def _worker_block(start: date, days: int, years: int, config: TrainConfig) -> pd.DataFrame:
    assert _history is not None
    return backtest_block(_history, start, days, years, config, _weather)


def backtest(
    history: pd.DataFrame,
    *,
    end: date,
    weeks: int,
    years: int,
    config: TrainConfig,
    retrain_every: int = 1,
    workers: int = 1,
    weather: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Rolling origin over `weeks` weeks ending on `end`: retrain every `retrain_every` weeks.

    Blocks are independent, so `workers` processes may run them in parallel;
    training is deterministic, so the results do not depend on `workers`.
    """
    if retrain_every < 1 or workers < 1:
        raise ValueError("retrain_every and workers must be at least 1")
    first = end - timedelta(days=DAYS_PER_WEEK * weeks - 1)
    blocks = [
        (
            first + timedelta(weeks=week),
            DAYS_PER_WEEK * min(retrain_every, weeks - week),
            years,
            config,
        )
        for week in range(0, weeks, retrain_every)
    ]
    if workers == 1 or len(blocks) == 1:
        return pd.concat([backtest_block(history, *block, weather) for block in blocks])
    # spawn, not fork: LightGBM's OpenMP runtime does not survive a fork
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(
        min(workers, len(blocks)), context, initializer=_set_inputs, initargs=(history, weather)
    ) as pool:
        return pd.concat(pool.map(_worker_block, *zip(*blocks, strict=True)))


def to_quantile_forecasts(quantiles: pd.DataFrame) -> list[QuantileForecast]:
    return [
        QuantileForecast(interval_start=start, p10=row[P10], p50=row[P50], p90=row[P90])
        for start, row in quantiles.iterrows()
    ]


def forecast_day(
    model: QuantileModel,
    load: pd.Series,
    target_day: date,
    weather: pd.DataFrame | None = None,
) -> list[QuantileForecast]:
    """Forecast one target day under the contract; refuses when lags or weather are missing."""
    features = build_features(load, [target_day], weather)
    used = [name for name in LOAD_FEATURES + WEATHER_FEATURES if name in model.features]
    if empty := [name for name in used if features[name].isna().all()]:
        raise InsufficientDataError(f"no data for {empty} on {target_day}")
    rows = to_quantile_forecasts(model.predict(features))
    check_forecast(ForecastRun(target_day), rows)
    return rows
