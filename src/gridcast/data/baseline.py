"""Naive baseline: the same local interval one week earlier, else two weeks earlier.

P10/P90 come from the empirical spread of the weekly-lag error over recent weeks.
Only observations before the run's data cutoff are read, so the forecast is the
same whenever it is computed.
"""

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from gridcast.domain.contract import TIMEZONE, ForecastRun, QuantileForecast
from gridcast.errors import InsufficientDataError

NAIVE_SOURCE = "naive"
NAIVE_VERSION = "weekly-v1"
MIN_RESIDUALS = 96


def shift_local(moment: datetime, days: int) -> datetime:
    """Same local wall-clock time `days` earlier, in UTC; DST days keep their wall time."""
    local = moment.astimezone(TIMEZONE)
    earlier = local.replace(tzinfo=None) - timedelta(days=days)
    return earlier.replace(tzinfo=TIMEZONE, fold=local.fold).astimezone(UTC)


def _lagged(history: pd.Series, moments: list[datetime], days: int) -> np.ndarray:
    lags = pd.DatetimeIndex([shift_local(moment, days) for moment in moments])
    return history.reindex(lags).to_numpy(dtype="float64")


def naive_forecast(run: ForecastRun, load: pd.Series, band_days: int) -> list[QuantileForecast]:
    """Forecast for `run.target_day` from `load` (MW, indexed by UTC interval start)."""
    history = load[load.index < run.data_cutoff].dropna()
    targets = list(run.intervals)
    p50 = _lagged(history, targets, 7)
    p50 = np.where(np.isnan(p50), _lagged(history, targets, 14), p50)
    if missing := int(np.isnan(p50).sum()):
        raise InsufficientDataError(
            f"{missing} intervals of {run.target_day} have no load one or two weeks earlier"
        )

    window = history[history.index >= run.data_cutoff - timedelta(days=band_days)]
    residuals = window.to_numpy() - _lagged(history, list(window.index), 7)
    residuals = residuals[~np.isnan(residuals)]
    low, high = 0.0, 0.0
    if len(residuals) >= MIN_RESIDUALS:
        low = min(float(np.quantile(residuals, 0.1)), 0.0)
        high = max(float(np.quantile(residuals, 0.9)), 0.0)

    return [
        QuantileForecast(interval_start=start, p10=value + low, p50=value, p90=value + high)
        for start, value in zip(targets, p50.tolist(), strict=True)
    ]
