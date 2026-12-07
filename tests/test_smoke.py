"""`gridcast smoke` against the real app on an in-memory store: what the canary analysis sees."""

import argparse
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gridcast import cli
from gridcast.api import smoke
from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.api.schemas import ForecastOut, Interval
from gridcast.api.serving_model import ServingModel
from gridcast.api.smoke import Check, Expected, forecast_problems, local_model, run_checks
from gridcast.domain.contract import TIMEZONE, day_intervals
from gridcast.modeling.history import LOAD
from gridcast.modeling.model import QuantileModel, TrainConfig
from gridcast.modeling.training import train
from gridcast.settings import Settings, get_settings
from tests.api_support import MemoryStore, grid_load
from tests.synthetic import synthetic_history

FIRST = date(2025, 9, 1)
DAYS = 120
LAST = FIRST + timedelta(days=DAYS - 1)
TODAY = LAST + timedelta(days=1)
TOMORROW = LAST + timedelta(days=2)
NOW = datetime.combine(TODAY, time(9, 0), TIMEZONE).astimezone(UTC)
CONFIG = TrainConfig(num_boost_round=40, min_data_in_leaf=50, calibration_days=14)
SETTINGS = Settings(naive_band_days=7, api_key=None)


@pytest.fixture(scope="module")
def model_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("model")
    history = synthetic_history(FIRST, DAYS)
    train(history[LOAD], LAST, 1, CONFIG).save(directory)
    return directory


@pytest.fixture(scope="module")
def load() -> pd.DataFrame:
    return grid_load(FIRST, DAYS)


MakeApi = Callable[..., TestClient]


@pytest.fixture
def make_api(load: pd.DataFrame, model_dir: Path) -> MakeApi:
    def factory(version: str | None = "gridcast:2", store: MemoryStore | None = None) -> TestClient:
        model = None if version is None else ServingModel(QuantileModel.load(model_dir), version)
        service = ForecastService(store or MemoryStore(load), model, SETTINGS, clock=lambda: NOW)
        return TestClient(create_app(service, SETTINGS))

    return factory


def by_name(checks: list[Check]) -> dict[str, Check]:
    return {check.name: check for check in checks}


def test_healthy_canary_passes_every_check(make_api: MakeApi, model_dir: Path) -> None:
    expected = Expected("gridcast:2", local_model(model_dir), require_model=True)
    checks = run_checks(make_api(), expected, baseline=make_api("gridcast:1"))
    assert [c.name for c in checks] == [
        "alive",
        "ready",
        "model",
        "forecast",
        "forecast vs baseline",
        "charging windows",
    ]
    assert all(c.ok for c in checks), checks
    assert by_name(checks)["forecast"].detail.startswith("model gridcast:2 (computed, current)")


def test_canary_serving_another_version_fails(make_api: MakeApi) -> None:
    # The bug a shared Service causes: the analysis reaches a stable pod.
    checks = by_name(run_checks(make_api("gridcast:1"), Expected("gridcast:2")))
    assert not checks["model"].ok
    assert checks["model"].detail == "version gridcast:1, expected gridcast:2"
    assert not checks["forecast"].ok


def test_model_must_match_the_one_in_the_image(make_api: MakeApi, model_dir: Path) -> None:
    other = {**(local_model(model_dir) or {}), "history_sha256": "something else"}
    checks = by_name(run_checks(make_api(), Expected("gridcast:2", other)))
    assert not checks["model"].ok
    assert "history_sha256 differs" in checks["model"].detail


def test_database_unreachable_canary_loses_to_baseline(
    make_api: MakeApi, load: pd.DataFrame
) -> None:
    # A wrong password: the pod is ready (the model loads) but cannot serve forecasts.
    down = MemoryStore(load)
    down.down = True
    checks = by_name(run_checks(make_api(store=down), Expected(), baseline=make_api("gridcast:1")))
    assert checks["ready"].ok
    assert checks["forecast"].ok  # an honest 503 is a valid answer on its own
    assert checks["forecast"].detail == "503 with Retry-After"
    assert not checks["forecast vs baseline"].ok
    assert "charging windows" not in checks


def test_both_unavailable_is_consistent(make_api: MakeApi, load: pd.DataFrame) -> None:
    down = MemoryStore(load)
    down.down = True
    checks = by_name(
        run_checks(make_api(store=down), Expected(), baseline=make_api("gridcast:1", down))
    )
    assert checks["forecast vs baseline"].ok


def test_fallback_answer_fails_when_the_model_is_required(make_api: MakeApi) -> None:
    checks = by_name(run_checks(make_api(None), Expected(require_model=True)))
    assert not checks["ready"].ok
    assert not checks["model"].ok
    assert not checks["forecast"].ok
    assert "naive" in checks["forecast"].detail


def test_degraded_canary_loses_to_a_model_baseline(make_api: MakeApi) -> None:
    checks = by_name(run_checks(make_api(None), Expected(), baseline=make_api("gridcast:1")))
    assert checks["forecast"].ok
    assert not checks["forecast vs baseline"].ok
    assert "not served by its model" in checks["forecast vs baseline"].detail


def unreachable() -> httpx.Client:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    return httpx.Client(base_url="http://stable", transport=httpx.MockTransport(refuse))


def test_unreachable_baseline_does_not_block(make_api: MakeApi) -> None:
    checks = by_name(run_checks(make_api(), Expected(), baseline=unreachable()))
    assert checks["forecast vs baseline"].ok
    assert "ConnectError" in checks["forecast vs baseline"].detail


def test_unreachable_api_fails_every_check() -> None:
    checks = run_checks(unreachable(), Expected())
    assert [c.ok for c in checks] == [False, False, False, False]


def test_wrong_status_and_schema_fail() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/forecasts"):
            return httpx.Response(200, json={"target_day": "2026-01-01"})
        return httpx.Response(401, json={"detail": "missing or wrong X-API-Key"})

    client = httpx.Client(base_url="http://api", transport=httpx.MockTransport(answer))
    checks = by_name(run_checks(client, Expected()))
    assert checks["model"].detail == "/v1/model 401"
    assert checks["forecast"].detail.startswith("schema:")

    client = httpx.Client(
        base_url="http://api", transport=httpx.MockTransport(lambda _: httpx.Response(500))
    )
    assert by_name(run_checks(client, Expected()))["forecast"].detail == "status 500"


def forecast_out(day: date, starts: tuple[datetime, ...], p10: float = 9_900.0) -> ForecastOut:
    return ForecastOut(
        target_day=day,
        source="model",
        model_version="gridcast:2",
        method="computed",
        degraded=False,
        issued_at=None,
        intervals=[Interval(interval_start=t, p10=p10, p50=10_000, p90=10_100) for t in starts],
    )


def test_forecast_contract_problems() -> None:
    day = date(2026, 10, 25)  # autumn switch: 100 intervals
    starts = day_intervals(day)
    assert forecast_problems(forecast_out(day, starts)) == []
    assert forecast_problems(forecast_out(day, starts[:96])) == ["96 intervals, expected 100"]
    assert forecast_problems(forecast_out(day, starts, p10=10_050)) == ["quantiles cross"]
    assert forecast_problems(forecast_out(day, starts, p10=float("nan"))) == ["non-finite values"]


def test_local_model_without_one(tmp_path: Path) -> None:
    assert local_model(None) is None
    assert local_model(tmp_path) is None


@pytest.fixture
def api_by_url(make_api: MakeApi, load: pd.DataFrame) -> dict[str, TestClient]:
    down = MemoryStore(load)
    down.down = True
    return {
        "http://canary": make_api(),
        "http://broken": make_api(store=down),
        "http://stable": make_api("gridcast:1"),
    }


@pytest.mark.parametrize(("url", "code"), [("http://canary", 0), ("http://broken", 1)])
def test_command_exit_code_and_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    api_by_url: dict[str, TestClient],
    model_dir: Path,
    url: str,
    code: int,
) -> None:
    monkeypatch.setattr(smoke, "_client_factory", lambda _: api_by_url.__getitem__)
    argv = ["smoke", url, "--baseline", "http://stable", "--expect-version", "gridcast:2"]
    assert cli.main([*argv, "--model-dir", str(model_dir)]) == code
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert {line["name"] for line in lines} >= {"alive", "model", "forecast vs baseline"}
    assert all(line["ok"] for line in lines) is (code == 0)


def test_command_without_baseline_uses_settings(
    monkeypatch: pytest.MonkeyPatch, api_by_url: dict[str, TestClient], model_dir: Path
) -> None:
    monkeypatch.setenv("GRIDCAST_MODEL_VERSION", "gridcast:2")
    monkeypatch.setenv("GRIDCAST_MODEL_DIR", str(model_dir))
    get_settings.cache_clear()
    try:
        monkeypatch.setattr(smoke, "_client_factory", lambda _: api_by_url.__getitem__)
        assert cli.main(["smoke", "http://canary", "--require-model"]) == 0
        args = argparse.Namespace(
            url="http://stable",
            baseline=None,
            day="tomorrow",
            expect_version=None,
            model_dir=None,
            require_model=False,
        )
        assert smoke.smoke(args, api_by_url.__getitem__) == 1  # stable serves gridcast:1
    finally:
        get_settings.cache_clear()


def test_client_sends_the_api_key() -> None:
    settings = Settings(api_key=SecretStr("secret"), http_timeout_seconds=7)
    with smoke._client_factory(settings)("http://api.example") as client:
        assert client.headers["X-API-Key"] == "secret"
        assert str(client.base_url) == "http://api.example"
        assert client.timeout.read == 7
    with smoke._client_factory(Settings(api_key=None))("http://api.example") as client:
        assert "X-API-Key" not in client.headers
