"""Runtime configuration, read from GRIDCAST_* environment variables."""

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import HttpUrl, SecretStr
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
    open_meteo_archive_url: HttpUrl = HttpUrl("https://archive-api.open-meteo.com/v1/archive")
    # Brussels; a single point is enough for a national load proxy.
    weather_latitude: float = 50.85
    weather_longitude: float = 4.35

    # Day-ahead prices for the site (Energy-Charts, about 2 requests a minute allowed).
    energy_charts_url: HttpUrl = HttpUrl("https://api.energy-charts.info")
    price_zone: str = "BE"

    http_timeout_seconds: float = 60.0

    # Storage: PostgreSQL for validated data, a raw store for source responses as received.
    # The raw store is a local path or https://<account>.blob.core.windows.net/<container>.
    database_url: SecretStr = SecretStr("postgresql+psycopg://gridcast:gridcast@localhost/gridcast")
    raw_store_url: str = ".data/raw"

    # Ingestion: an empty database is filled from history_start in chunks;
    # afterwards each run re-reads the last days of history.
    history_start: date = date(2015, 1, 1)
    ingest_lookback_days: int = 3
    ingest_chunk_days: int = 366

    # Validation bounds in MW for measured load and Elia forecasts.
    load_min_mw: float = 3_000.0
    load_max_mw: float = 20_000.0
    forecast_max_mw: float = 25_000.0
    # Elia history has a few short holes (e.g. 4 intervals on 2021-10-31); longer gaps fail.
    max_load_gap_intervals: int = 8

    # Weather forecasts archived daily for model v2.
    weather_variables: tuple[str, ...] = (
        "temperature_2m",
        "apparent_temperature",
        "relative_humidity_2m",
        "cloud_cover",
        "shortwave_radiation",
        "wind_speed_10m",
        "precipitation",
    )
    weather_forecast_days: int = 3
    # Day-ahead weather kept for serving: enough past days for every reference day.
    weather_day_ahead_past_days: int = 92

    # Naive baseline: P10/P90 from residuals of the weekly lag over this window.
    naive_band_days: int = 28

    # Watchdog: newest stored measurement may lag the data cutoff by at most this.
    watchdog_max_load_lag_minutes: int = 120

    # Modeling: training window, backtest and promotion gate. Starting values,
    # to be revisited after the first backtests.
    history_path: Path = Path("data/ods001.parquet")
    weather_path: Path | None = None  # weather history Parquet for weather feature sets
    train_years: int = 10
    backtest_weeks: int = 52  # a whole year, so every season is in the gate
    backtest_retrain_weeks: int = 4
    backtest_workers: int = 1
    model_seed: int = 42
    gate_mae_tolerance: float = 0.01
    gate_coverage_min: float = 0.70
    gate_coverage_max: float = 0.90
    gate_min_common_days: int = 28

    # API. The served model is baked into the image; its version comes from the
    # model's metadata unless set here. Without api_key, /v1/* is open.
    model_dir: Path | None = None
    model_version: str | None = None
    api_key: SecretStr | None = None
    api_host: str = "0.0.0.0"  # the pod listens on all interfaces
    api_port: int = 8000
    api_db_timeout_seconds: int = 5
    api_retry_after_seconds: int = 300
    api_cache_days: int = 7
    window_count: int = 3
    window_metric_days: int = 14
    summary_days: int = 28

    # Azure ML pipeline job: compute cluster (infra/modules/ml.bicep) and experiment.
    aml_compute: str = "cpu-cluster"
    aml_experiment: str = "gridcast-train"
    # Weekly refresh of the champion's own feature set: compared with the champion's
    # admitted backtest on common days, looser than gate_mae_tolerance (weekly noise).
    gate_refresh_mae_tolerance: float = 0.05
    gate_refresh_min_days: int = 28


@lru_cache
def get_settings() -> Settings:
    return Settings()
