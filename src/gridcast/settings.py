"""Runtime configuration, read from GRIDCAST_* environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import HttpUrl
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GRIDCAST_", env_file=".env", extra="ignore")

    elia_base_url: HttpUrl = HttpUrl("https://opendata.elia.be/api/explore/v2.1/catalog/datasets")
    elia_history_dataset: str = "ods001"
    elia_recent_dataset: str = "ods002"

    open_meteo_forecast_url: HttpUrl = HttpUrl("https://api.open-meteo.com/v1/forecast")
    open_meteo_previous_runs_url: HttpUrl = HttpUrl(
        "https://previous-runs-api.open-meteo.com/v1/forecast"
    )
    # Brussels; a single point is enough for a national load proxy.
    weather_latitude: float = 50.85
    weather_longitude: float = 4.35

    http_timeout_seconds: float = 30.0

    # Modeling: training window, backtest and promotion gate. Starting values,
    # to be revisited after the first backtests.
    history_path: Path = Path("data/ods001.parquet")
    train_years: int = 10
    backtest_weeks: int = 8
    model_seed: int = 42
    gate_mae_tolerance: float = 0.01
    gate_coverage_min: float = 0.70
    gate_coverage_max: float = 0.90


@lru_cache
def get_settings() -> Settings:
    return Settings()
