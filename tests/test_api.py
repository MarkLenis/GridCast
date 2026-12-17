"""API and fallback chain on an in-memory store: every step of the chain, every endpoint."""

import re
import tomllib
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gridcast import __version__
from gridcast.api.app import create_app, model_problem
from gridcast.api.chain import ForecastService, ForecastUnavailableError, Method
from gridcast.api.serving_model import ServingModel, trial_forecast
from gridcast.domain.contract import TIMEZONE, day_intervals, local_day_bounds
from gridcast.domain.weather import known_at, per_interval
from gridcast.modeling.history import LOAD
from gridcast.modeling.model import QuantileModel, TrainConfig
from gridcast.modeling.training import train
from gridcast.settings import Settings
from tests.api_support import MemoryStore, as_forecast, flat_forecast, grid_load
from tests.synthetic import synthetic_history

FIRST = date(2025, 9, 1)
DAYS = 120
LAST = FIRST + timedelta(days=DAYS - 1)  # last measured day
TODAY = LAST + timedelta(days=1)
TOMORROW = LAST + timedelta(days=2)
NOW = datetime.combine(TODAY, time(9, 0), TIMEZONE).astimezone(UTC)
PAST = LAST - timedelta(days=3)
DST_DAY = date(2025, 10, 26)
CONFIG = TrainConfig(num_boost_round=40, min_data_in_leaf=50, calibration_days=14)
SETTINGS = Settings(naive_band_days=7, api_retry_after_seconds=120, api_key=None)


@pytest.fixture(scope="module")
def load() -> pd.DataFrame:
    return grid_load(FIRST, DAYS)


@pytest.fixture(scope="module")
def model() -> ServingModel:
    history = synthetic_history(FIRST, DAYS)
    return ServingModel(train(history[LOAD], LAST, 1, CONFIG), "v1-test")


MakeService = Callable[..., ForecastService]


@pytest.fixture
def make_service(load: pd.DataFrame) -> MakeService:
    def factory(
        store: MemoryStore | None = None,
        model: ServingModel | None = None,
        settings: Settings = SETTINGS,
    ) -> ForecastService:
        return ForecastService(store or MemoryStore(load), model, settings, clock=lambda: NOW)

    return factory


def client(service: ForecastService, settings: Settings = SETTINGS) -> TestClient:
    return TestClient(create_app(service, settings))


# Fallback chain


def test_stored_forecast_of_the_served_model(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    store = MemoryStore(
        load,
        [
            flat_forecast(TOMORROW, "model", "v1-test", NOW - timedelta(hours=2)),
            flat_forecast(TOMORROW, "model", "v0", NOW - timedelta(hours=1)),
        ],
    )
    served = make_service(store, model).forecast(TOMORROW)
    assert (served.source, served.model_version) == ("model", "v1-test")
    assert served.method is Method.STORED
    assert not served.degraded
    assert served.issued_at == NOW - timedelta(hours=2)
    assert store.saved == []


def test_model_computes_and_stores_tomorrow(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    store = MemoryStore(load)
    service = make_service(store, model)
    served = service.forecast(TOMORROW)
    assert (served.source, served.method, served.degraded) == ("model", Method.COMPUTED, False)
    assert len(served.rows) == 96
    assert all(r.p10 <= r.p50 <= r.p90 for r in served.rows)
    assert 5_000 < np.mean([r.p50 for r in served.rows]) < 15_000
    (saved,) = store.saved
    assert (saved.source, saved.model_version, saved.issued_at) == ("model", "v1-test", NOW)
    again = service.forecast(TOMORROW)
    assert again.method is Method.STORED
    assert again.rows == served.rows


def test_model_forecast_of_a_started_day_is_not_stored(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    store = MemoryStore(load)
    served = make_service(store, model).forecast(PAST)
    assert served.method is Method.COMPUTED
    assert store.saved == []


def test_earlier_model_version_when_the_model_cannot_forecast(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    store = MemoryStore(load.assign(load_mw=np.nan), [flat_forecast(PAST, "model", "v0", NOW)])
    served = make_service(store, model).forecast(PAST)
    assert (served.source, served.model_version, served.degraded) == ("model", "v0", True)


def test_no_model_forecast_before_the_data_cutoff(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    # Two days ahead the run's cutoff (local midnight tomorrow) has not passed yet.
    later = TOMORROW + timedelta(days=1)
    store = MemoryStore(load)
    served = make_service(store, model).forecast(later)
    assert (served.source, served.degraded) == ("naive", True)
    assert store.saved == []


def test_elia_day_ahead_without_a_model(make_service: MakeService, load: pd.DataFrame) -> None:
    served = make_service().forecast(PAST)
    assert (served.source, served.model_version) == ("elia", "day_ahead")
    assert (served.method, served.degraded, served.issued_at) == (Method.STORED, True, None)
    expected = load["day_ahead_p50"].reindex(pd.DatetimeIndex(day_intervals(PAST)))
    assert [r.p50 for r in served.rows] == expected.tolist()


def test_elia_week_ahead_has_no_band(make_service: MakeService, load: pd.DataFrame) -> None:
    store = MemoryStore(load.assign(day_ahead_p50=np.nan))
    served = make_service(store).forecast(PAST)
    assert served.model_version == "week_ahead"
    assert all(r.p10 == r.p50 == r.p90 for r in served.rows)


def test_elia_band_is_ordered(make_service: MakeService, load: pd.DataFrame) -> None:
    # Elia's band can sit on one side of its own P50.
    store = MemoryStore(load.assign(day_ahead_p10=load["day_ahead_p50"] + 10))
    served = make_service(store).forecast(PAST)
    assert all(r.p10 == r.p50 <= r.p90 for r in served.rows)


def test_naive_stored_then_computed(make_service: MakeService, load: pd.DataFrame) -> None:
    stored = flat_forecast(TOMORROW, "naive", "weekly-v1", NOW - timedelta(hours=3), 9_000)
    served = make_service(MemoryStore(load, [stored])).forecast(TOMORROW)
    assert (served.source, served.method, served.degraded) == ("naive", Method.STORED, True)
    assert served.rows == stored.rows

    computed = make_service(MemoryStore(load)).forecast(TOMORROW)
    assert (computed.source, computed.method) == ("naive", Method.COMPUTED)
    week_ago = load["load_mw"].reindex(pd.DatetimeIndex(day_intervals(TOMORROW - timedelta(7))))
    assert [r.p50 for r in computed.rows] == week_ago.tolist()


def test_dst_days_keep_their_interval_count(make_service: MakeService) -> None:
    assert len(make_service().forecast(DST_DAY).rows) == 100


def test_cache_when_the_database_is_down(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    store = MemoryStore(load)
    service = make_service(store, model)
    first = service.forecast(TOMORROW)
    store.down = True
    cached = service.forecast(TOMORROW)
    assert (cached.method, cached.degraded, cached.source) == (Method.CACHED, True, "model")
    assert cached.rows == first.rows
    with pytest.raises(ForecastUnavailableError, match="database unavailable"):
        service.forecast(PAST)


def test_cache_keeps_recent_days_only(make_service: MakeService, load: pd.DataFrame) -> None:
    store = MemoryStore(load)
    service = make_service(store, settings=replace_settings(api_cache_days=7))
    service.forecast(TODAY - timedelta(days=20))
    service.forecast(PAST)
    store.down = True
    service.forecast(PAST)
    with pytest.raises(ForecastUnavailableError):
        service.forecast(TODAY - timedelta(days=20))


def test_nothing_left(make_service: MakeService) -> None:
    with pytest.raises(ForecastUnavailableError, match="no load one or two weeks earlier"):
        make_service().forecast(TOMORROW + timedelta(days=30))


def replace_settings(**changes: Any) -> Settings:
    return SETTINGS.model_copy(update=changes)


# HTTP


def test_health_and_readiness(make_service: MakeService, model: ServingModel) -> None:
    ready = client(make_service(model=model))
    assert ready.get("/healthz").json() == {"status": "ok", "detail": None}
    assert ready.get("/readyz").json()["status"] == "ready"
    response = client(make_service()).get("/readyz")
    assert response.status_code == 503
    assert response.json()["detail"] == "no model in this image"


def test_broken_model_is_not_ready(model: ServingModel) -> None:
    broken = QuantileModel(model.model.config, {}, 0.0)
    problem = model_problem(ServingModel(broken, "broken"))
    assert problem is not None
    assert problem.startswith("trial forecast failed")


def test_forecast_endpoint(make_service: MakeService, model: ServingModel) -> None:
    api = client(make_service(model=model))
    body = api.get("/v1/forecasts/tomorrow").json()
    assert body["target_day"] == TOMORROW.isoformat()
    assert (body["source"], body["model_version"], body["method"]) == (
        "model",
        "v1-test",
        "computed",
    )
    assert body["degraded"] is False
    assert len(body["intervals"]) == 96
    first = body["intervals"][0]
    assert datetime.fromisoformat(first["interval_start"]) == local_day_bounds(TOMORROW)[0]
    assert api.get(f"/v1/forecasts/{TOMORROW}").json()["method"] == "stored"
    assert api.get("/v1/forecasts/today").json()["target_day"] == TODAY.isoformat()
    assert len(api.get(f"/v1/forecasts/{DST_DAY}").json()["intervals"]) == 100


@pytest.mark.parametrize("day", ["2025-13-01", "next-week", "20251201"])
def test_bad_day(make_service: MakeService, day: str) -> None:
    assert client(make_service()).get(f"/v1/forecasts/{day}").status_code == 422


@pytest.mark.parametrize("day", ["0001-01-01", "9999-12-31", TODAY - timedelta(days=1001)])
def test_day_out_of_range(make_service: MakeService, day: str | date) -> None:
    api = client(make_service())
    for path in ("forecasts/{}", "forecasts/{}/elia", "charging-windows/{}"):
        assert api.get("/v1/" + path.format(day)).status_code == 422


def test_a_week_ahead_is_the_last_day_in_range(make_service: MakeService) -> None:
    api = client(make_service())
    assert api.get(f"/v1/forecasts/{TODAY + timedelta(days=8)}").status_code == 422
    assert api.get(f"/v1/forecasts/{TODAY + timedelta(days=7)}").status_code != 422


def test_unavailable_is_503_with_retry_after(make_service: MakeService, load: pd.DataFrame) -> None:
    store = MemoryStore(load)
    api = client(make_service(store))
    early = api.get(f"/v1/forecasts/{FIRST - timedelta(days=30)}")  # before any history
    assert early.status_code == 503
    assert early.headers["retry-after"] == "120"
    store.down = True
    down = api.get(f"/v1/forecasts/{PAST}")
    assert (down.status_code, down.headers["retry-after"]) == (503, "120")
    assert api.get("/v1/metrics/summary").status_code == 503


def test_api_key(make_service: MakeService) -> None:
    settings = replace_settings(api_key=SecretStr("s3cret"))
    api = client(make_service(settings=settings), settings)
    assert api.get(f"/v1/forecasts/{PAST}").status_code == 401
    assert api.get(f"/v1/forecasts/{PAST}", headers={"X-API-Key": "wrong"}).status_code == 401
    assert api.get(f"/v1/forecasts/{PAST}", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert api.get("/healthz").status_code == 200


def test_charging_windows(make_service: MakeService, model: ServingModel) -> None:
    api = client(make_service(model=model))
    body = api.get("/v1/charging-windows/tomorrow", params={"hours": 2.5, "count": 2}).json()
    assert (body["hours"], body["source"], body["degraded"]) == (2.5, "model", False)
    assert len(body["best"]) == len(body["peak"]) == 2
    for window in body["best"] + body["peak"]:
        start, end = (datetime.fromisoformat(window[k]) for k in ("start", "end"))
        assert end - start == timedelta(hours=2.5)
    assert body["best"][0]["mean_p50_mw"] < body["peak"][0]["mean_p50_mw"]
    default = api.get("/v1/charging-windows/tomorrow").json()
    assert (default["hours"], len(default["best"])) == (3.0, SETTINGS.window_count)


@pytest.mark.parametrize("hours", [0, 0.3, 13])
def test_charging_window_length(make_service: MakeService, hours: float) -> None:
    response = client(make_service()).get(f"/v1/charging-windows/{PAST}?hours={hours}")
    assert response.status_code == 422


def test_model_endpoint(make_service: MakeService, model: ServingModel) -> None:
    response = client(make_service(model=model)).get("/v1/model")
    body = response.json()
    assert (body["version"], body["ready"]) == ("v1-test", True)
    assert body["api_version"] == response.headers["X-API-Version"] == __version__
    assert body["metadata"]["trained_through"] == LAST.isoformat()
    assert body["metadata"]["config"]["feature_set"] == "v1"
    assert client(make_service()).get("/v1/model").status_code == 404


def test_every_response_names_the_api_version(make_service: MakeService) -> None:
    api = client(make_service())
    assert api.get("/healthz").headers["X-API-Version"] == __version__
    assert api.get("/v1/model").headers["X-API-Version"] == __version__


def test_api_version_is_the_package_version() -> None:
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert __version__ == project["project"]["version"] == metadata.version("gridcast")
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_error_summary(make_service: MakeService, load: pd.DataFrame) -> None:
    days = [TODAY - timedelta(days=d) for d in range(1, 4)]
    rows = []
    for day in days:
        for source, version, mae in (("model", "v1", 100.0), ("naive", "weekly-v1", 400.0)):
            rows.append(
                {
                    "target_day": day,
                    "source": source,
                    "model_version": version,
                    "intervals": 96,
                    "mae": mae,
                    "rmse": mae * 1.2,
                    "pinball": mae / 4 if source == "model" else None,
                    "coverage": 0.8 if source == "model" else None,
                }
            )
    rows.append({**rows[0], "source": "elia", "model_version": "day_ahead", "mae": 200.0})
    old = {**rows[0], "target_day": TODAY - timedelta(days=60)}
    store = MemoryStore(load, scores=pd.DataFrame([*rows, old]))
    body = client(make_service(store)).get("/v1/metrics/summary", params={"days": 7}).json()
    assert body["end"] == LAST.isoformat()
    series = {(s["source"], s["model_version"]): s for s in body["series"]}
    assert list(series) == [("elia", "day_ahead"), ("model", "v1"), ("naive", "weekly-v1")]
    model_row = series[("model", "v1")]
    assert (model_row["days"], model_row["mae"]) == (3, 100.0)
    assert model_row["coverage"] == pytest.approx(0.8)
    assert model_row["skill_vs_naive"] == pytest.approx(0.75)
    assert series[("elia", "day_ahead")]["skill_vs_naive"] == pytest.approx(0.5)
    assert series[("naive", "weekly-v1")]["skill_vs_naive"] is None
    assert series[("naive", "weekly-v1")]["pinball"] is None
    assert set(model_row["mae_by_day_type"]) <= {"workday", "weekend", "holiday"}
    empty = client(make_service()).get("/v1/metrics/summary").json()
    assert empty["series"] == []


def test_window_metrics(make_service: MakeService, load: pd.DataFrame) -> None:
    perfect = as_forecast(LAST, load["load_mw"], "model", NOW)
    inverted = as_forecast(LAST - timedelta(days=1), -load["load_mw"], "model", NOW)
    store = MemoryStore(load, [perfect, inverted])
    api = client(make_service(store))
    body = api.get("/v1/metrics/charging-windows", params={"days": 3, "hours": 2}).json()
    assert (body["start"], body["end"], body["hours"]) == (
        (LAST - timedelta(days=2)).isoformat(),
        LAST.isoformat(),
        2.0,
    )
    series = {(s["source"], s["model_version"]): s for s in body["series"]}
    assert set(series) == {("elia", "day_ahead"), ("elia", "week_ahead"), ("model", "test")}
    assert series[("elia", "day_ahead")]["days"] == 3
    ours = series[("model", "test")]
    assert (ours["days"], ours["hit_rate"]) == (2, 0.5)
    by_day = {(d["day"], d["source"]): d for d in body["days"]}
    best = by_day[(LAST.isoformat(), "model")]
    assert (best["regret_mw"], best["hit"]) == (0.0, True)
    assert best["recommended_start"] == best["best_start"]
    assert by_day[((LAST - timedelta(days=1)).isoformat(), "model")]["regret_mw"] > 0


def test_window_metrics_skip_unmeasured_days(make_service: MakeService, load: pd.DataFrame) -> None:
    gap = load.copy()
    gap.loc[pd.Timestamp(day_intervals(LAST)[5]), "load_mw"] = np.nan
    body = client(make_service(MemoryStore(gap))).get("/v1/metrics/charging-windows?days=1")
    assert body.json()["series"] == []


def test_openapi_lists_every_endpoint(make_service: MakeService) -> None:
    paths = client(make_service()).get("/openapi.json").json()["paths"]
    assert set(paths) == {
        "/healthz",
        "/readyz",
        "/v1/forecasts/{day}",
        "/v1/forecasts/{day}/elia",
        "/v1/charging-windows/{day}",
        "/v1/model",
        "/v1/metrics/summary",
        "/v1/metrics/charging-windows",
        "/v1/metrics/daily",
        "/v1/history",
        "/v1/runs",
        "/v1/status",
        "/v1/decisions",
    }


def test_cached_answer_is_marked(
    make_service: MakeService, load: pd.DataFrame, model: ServingModel
) -> None:
    store = MemoryStore(load)
    api = client(make_service(store, model))
    api.get("/v1/forecasts/tomorrow")
    store.down = True
    body = api.get("/v1/charging-windows/tomorrow").json()
    assert (body["source"], body["degraded"]) == ("model", True)


# Weather models

WEATHER_SET = "v2"
FLAT_WEATHER = {"temperature": 8.0, "solar": 40.0, "cloud_cover": 60.0, "wind_speed": 12.0}


def weather_rows(first: date, last: date, fetched_at: datetime) -> pd.DataFrame:
    stamps = pd.date_range(
        local_day_bounds(first)[0] - timedelta(hours=1),
        local_day_bounds(last)[1] + timedelta(hours=1),
        freq="1h",
    )
    return pd.DataFrame(
        [
            {"valid_at": t, "variable": name, "value": value, "fetched_at": fetched_at}
            for t in stamps
            for name, value in FLAT_WEATHER.items()
        ]
    )


@pytest.fixture(scope="module")
def weather_model() -> ServingModel:
    history = synthetic_history(FIRST, DAYS)
    rows = weather_rows(FIRST, LAST, NOW - timedelta(days=1))
    weather = per_interval(known_at(rows, NOW))
    config = replace(CONFIG, feature_set=WEATHER_SET)
    return ServingModel(train(history[LOAD], LAST, 1, config, weather), "v2-test")


def test_weather_model_uses_stored_weather(
    make_service: MakeService, load: pd.DataFrame, weather_model: ServingModel
) -> None:
    store = MemoryStore(load)
    store.weather_rows = weather_rows(FIRST, TOMORROW, NOW - timedelta(hours=3))
    served = make_service(store, weather_model).forecast(TOMORROW)
    assert (served.source, served.method, served.degraded) == ("model", Method.COMPUTED, False)
    assert weather_model.model.uses_weather


def test_weather_model_falls_back_without_weather(
    make_service: MakeService, load: pd.DataFrame, weather_model: ServingModel
) -> None:
    served = make_service(MemoryStore(load), weather_model).forecast(TOMORROW)
    assert (served.source, served.degraded) == ("naive", True)


def test_weather_fetched_after_the_issue_time_is_not_used(
    make_service: MakeService, load: pd.DataFrame, weather_model: ServingModel
) -> None:
    store = MemoryStore(load)
    past = weather_rows(FIRST, TODAY, NOW - timedelta(hours=3))
    late = weather_rows(TOMORROW, TOMORROW, NOW + timedelta(minutes=1))
    store.weather_rows = pd.concat([past, late], ignore_index=True)
    served = make_service(store, weather_model).forecast(TOMORROW)
    assert (served.source, served.degraded) == ("naive", True)


def test_trial_forecast_of_a_weather_model(weather_model: ServingModel) -> None:
    trial_forecast(weather_model.model)
