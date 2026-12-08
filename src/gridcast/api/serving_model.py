"""The model baked into the image: loading, version and the startup trial forecast."""

import math
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from gridcast.domain.contract import INTERVAL, local_day_bounds
from gridcast.domain.features import WEEKDAY_LAGS
from gridcast.errors import ContractViolationError
from gridcast.modeling.model import METADATA_FILE, QuantileModel
from gridcast.modeling.training import forecast_day
from gridcast.settings import Settings

TRIAL_DAY = date(2026, 1, 15)
TRIAL_LOAD_MW = 10_000.0
TRIAL_WEATHER = {"temperature": 5.0, "solar": 50.0, "cloud_cover": 70.0, "wind_speed": 15.0}


@dataclass(frozen=True)
class ServingModel:
    model: QuantileModel
    version: str


def load_serving_model(settings: Settings) -> ServingModel | None:
    """The model in `model_dir`, or None when the image carries no model."""
    directory = settings.model_dir
    if directory is None or not (directory / METADATA_FILE).is_file():
        return None
    model = QuantileModel.load(directory)
    version = settings.model_version or str(model.metadata.get("version") or directory.name)
    return ServingModel(model, version)


def trial_forecast(model: QuantileModel) -> None:
    """Forecast a fixed day from a flat load; raises unless every interval is finite."""
    start = local_day_bounds(TRIAL_DAY - timedelta(days=max(WEEKDAY_LAGS) + 1))[0]
    end = local_day_bounds(TRIAL_DAY)[0]
    index = pd.date_range(start, end, freq=INTERVAL, inclusive="left")
    weather = None
    if model.uses_weather:
        days = pd.date_range(start, local_day_bounds(TRIAL_DAY)[1], freq=INTERVAL, inclusive="left")
        weather = pd.DataFrame(TRIAL_WEATHER, index=days)
    rows = forecast_day(model, pd.Series(TRIAL_LOAD_MW, index=index), TRIAL_DAY, weather)
    if not all(math.isfinite(v) for row in rows for v in (row.p10, row.p50, row.p90)):
        raise ContractViolationError("trial forecast is not finite")
