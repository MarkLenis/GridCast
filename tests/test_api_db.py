"""API on a real PostgreSQL, the `serve` command and an unreachable database."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select

from gridcast import cli
from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.api.serving_model import ServingModel, load_serving_model
from gridcast.api.store import SqlStore
from gridcast.domain.contract import TIMEZONE, ForecastRun, day_intervals
from gridcast.errors import StoreUnavailableError
from gridcast.modeling.history import LOAD
from gridcast.modeling.model import TrainConfig
from gridcast.modeling.training import train
from gridcast.settings import Settings, get_settings
from gridcast.storage import repository
from tests.api_support import flat_forecast, grid_load
from tests.synthetic import synthetic_history

FIRST = date(2025, 9, 1)
DAYS = 100
LAST = FIRST + timedelta(days=DAYS - 1)
TOMORROW = LAST + timedelta(days=2)
NOW = datetime.combine(LAST + timedelta(days=1), time(9, 0), TIMEZONE).astimezone(UTC)
CONFIG = TrainConfig(num_boost_round=30, min_data_in_leaf=50, calibration_days=14)
UNREACHABLE = "postgresql+psycopg://gridcast@127.0.0.1:1/gridcast"


@pytest.fixture(scope="module")
def model() -> ServingModel:
    history = synthetic_history(FIRST, DAYS)
    return ServingModel(train(history[LOAD], LAST, 1, CONFIG), "v1-db")


@pytest.fixture
def filled(engine: Engine) -> Engine:
    with engine.begin() as conn:
        repository.upsert_load(conn, grid_load(FIRST, DAYS).reset_index(), "ods001")
    return engine


def unreachable() -> Engine:
    return create_engine(UNREACHABLE, connect_args={"connect_timeout": 1})


def test_sql_store_round_trip(filled: Engine) -> None:
    store = SqlStore(filled)
    day = LAST - timedelta(days=1)
    for version, hours in (("v0", 30), ("v1", 20)):
        stored = flat_forecast(day, "model", version, NOW - timedelta(hours=hours))
        store.save_forecast(
            source="model",
            model_version=version,
            target_day=day,
            issued_at=stored.issued_at,
            data_cutoff=ForecastRun(day).data_cutoff,
            rows=stored.rows,
        )
    found = store.stored_forecasts(day)
    assert [f.model_version for f in found] == ["v1", "v0"]
    assert all(f.complete(ForecastRun(day)) for f in found)
    assert store.stored_forecasts(LAST) == []

    start, end = day_intervals(day)[0], day_intervals(day)[-1] + timedelta(minutes=15)
    load = store.load(start, end)
    assert len(load) == 96
    assert load["most_recent_p50"].isna().all()

    with filled.begin() as conn:
        repository.upsert_scores(
            conn,
            [
                {
                    "target_day": day,
                    "source": "model",
                    "model_version": "v1",
                    "intervals": 96,
                    "mae": 100.0,
                    "rmse": 120.0,
                    "pinball": None,
                    "coverage": None,
                }
            ],
        )
    assert store.scores(day, day)["mae"].tolist() == [100.0]


def test_api_computes_stores_and_survives_outage(filled: Engine, model: ServingModel) -> None:
    settings = Settings(naive_band_days=7)
    service = ForecastService(SqlStore(filled), model, settings, clock=lambda: NOW)
    api = TestClient(create_app(service, settings))
    body = api.get("/v1/forecasts/tomorrow").json()
    assert (body["target_day"], body["method"], body["degraded"]) == (
        TOMORROW.isoformat(),
        "computed",
        False,
    )
    with filled.connect() as conn:
        stored = conn.scalar(
            select(func.count()).where(repository.FORECASTS.c.model_version == "v1-db")
        )
    assert stored == 96
    assert api.get("/v1/forecasts/tomorrow").json()["method"] == "stored"

    service.store = SqlStore(unreachable())
    cached = api.get("/v1/charging-windows/tomorrow").json()
    assert (cached["source"], cached["degraded"]) == ("model", True)
    assert api.get(f"/v1/forecasts/{LAST}").status_code == 503


def test_unreachable_database() -> None:
    store = SqlStore(unreachable())
    # Nothing of the driver's message (server, port, user) reaches the client.
    with pytest.raises(StoreUnavailableError, match=r"^database unavailable$"):
        store.stored_forecasts(LAST)
    with pytest.raises(StoreUnavailableError):
        store.load(NOW, NOW)


@pytest.fixture
def model_dir(model: ServingModel, tmp_path: Path) -> Path:
    directory = tmp_path / "v1-disk"
    model.model.save(directory)
    return directory


@pytest.fixture
def serve_env(monkeypatch: pytest.MonkeyPatch, model_dir: Path) -> Iterator[None]:
    monkeypatch.setenv("GRIDCAST_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("GRIDCAST_DATABASE_URL", UNREACHABLE)
    monkeypatch.setenv("GRIDCAST_API_DB_TIMEOUT_SECONDS", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_serve_builds_the_app_from_settings(
    serve_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append({"app": app, **kw}))
    assert cli.main(["serve", "--port", "9001"]) == 0
    (call,) = calls
    assert (call["host"], call["port"]) == ("0.0.0.0", 9001)
    api = TestClient(call["app"])
    assert api.get("/readyz").json()["status"] == "ready"
    assert api.get("/v1/model").json()["version"] == "v1-disk"
    assert api.get("/v1/forecasts/tomorrow").status_code == 503


def test_model_version_and_missing_model(model_dir: Path, tmp_path: Path) -> None:
    named = load_serving_model(Settings(model_dir=model_dir, model_version="v7"))
    assert named is not None
    assert named.version == "v7"
    assert load_serving_model(Settings(model_dir=tmp_path / "empty")) is None
    assert load_serving_model(Settings(model_dir=None)) is None


def test_stored_naive_from_the_daily_cycle(filled: Engine) -> None:
    rows = flat_forecast(TOMORROW, "naive", "weekly-v1", NOW).rows
    with filled.begin() as conn:
        repository.insert_forecast(
            conn,
            source="naive",
            model_version="weekly-v1",
            target_day=TOMORROW,
            issued_at=NOW,
            data_cutoff=ForecastRun(TOMORROW).data_cutoff,
            rows=rows,
        )
    settings = Settings(naive_band_days=7)
    service = ForecastService(SqlStore(filled), None, settings, clock=lambda: NOW)
    served = service.forecast(TOMORROW)
    assert (served.source, served.method, served.degraded) == ("naive", "stored", True)
    assert pd.Series([r.p50 for r in served.rows]).eq(10_000).all()
