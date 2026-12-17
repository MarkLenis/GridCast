"""Read-only endpoints for the site and the snapshot export, on an in-memory store."""

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.api.export import INDEX_FILE, META_FILE, export
from gridcast.api.prices import PRICE_SOURCE
from gridcast.api.views import gridcast_series, group_runs, public_error
from gridcast.data.backtest import BACKTEST_SOURCE, backtest_days
from gridcast.domain.contract import TIMEZONE, day_intervals, local_day_bounds
from gridcast.errors import SourceUnavailableError
from gridcast.settings import Settings
from gridcast.sources.energy_charts import EnergyChartsClient, PricePoint, PriceSeries
from tests.api_support import MemoryStore, flat_forecast, grid_load
from tests.conftest import Handler, energy_charts_body, json_response

FIRST = date(2025, 9, 1)
DAYS = 90
LAST = FIRST + timedelta(days=DAYS - 1)  # yesterday, the last measured day
TODAY = LAST + timedelta(days=1)
NOW = datetime.combine(TODAY, time(9, 0), TIMEZONE).astimezone(UTC)
LIVE_FROM = LAST - timedelta(days=4)  # the daily cycle forecast the last five days
DST_DAY = date(2025, 10, 26)  # 100 intervals
SETTINGS = Settings(naive_band_days=7, api_key=None)
RUN_URL = "https://github.com/MarkLenis/GridCast/actions/runs/{}"


def scores_frame(days: list[date]) -> pd.DataFrame:
    rows = []
    for day in days:
        backtest = day < LIVE_FROM
        ours = ("backtest", "v2") if backtest else ("model", "v2")
        for (source, version), mae in (
            (ours, 250.0),
            (("elia", "day_ahead"), 300.0),
            (("elia", "week_ahead"), 400.0),
            (("naive", "weekly-v1"), 500.0),
        ):
            rows.append(
                {
                    "target_day": day,
                    "source": source,
                    "model_version": version,
                    "intervals": len(day_intervals(day)),
                    "mae": mae,
                    "rmse": mae * 1.3,
                    "pinball": mae / 3 if source != "elia" or version == "day_ahead" else None,
                    "coverage": 0.8125 if version != "week_ahead" else None,
                }
            )
    return pd.DataFrame(rows)


def run_row(
    ident: int, command: str, started: datetime, status: str = "ok", **extra: Any
) -> dict[str, Any]:
    return {
        "id": ident,
        "command": command,
        "trigger": extra.pop("trigger", "schedule"),
        "status": status,
        "started_at": started,
        "finished_at": started + timedelta(minutes=1),
        "target_day": None,
        "detail": extra.pop("detail", {}),
        "run_url": extra.pop("run_url", None),
    }


@pytest.fixture(scope="module")
def load() -> pd.DataFrame:
    return grid_load(FIRST, DAYS)


@pytest.fixture
def store(load: pd.DataFrame) -> MemoryStore:
    days = [FIRST + timedelta(days=offset) for offset in range(DAYS)]
    issued = NOW - timedelta(days=200)
    forecasts = [
        flat_forecast(day, BACKTEST_SOURCE, "v2", issued, p50=9_000.0)
        for day in days
        if day < LIVE_FROM + timedelta(days=2)  # overlaps the live days on purpose
    ]
    forecasts += [
        flat_forecast(
            day,
            "model",
            "v2",
            datetime.combine(day - timedelta(days=1), time(9), TIMEZONE),
            p50=10_000.0,
        )
        for day in days
        if day >= LIVE_FROM
    ]
    forecasts.append(flat_forecast(TODAY + timedelta(days=1), "model", "v2", NOW, p50=10_000.0))
    forecasts += [flat_forecast(day, "naive", "weekly-v1", NOW, p50=8_000.0) for day in days[-10:]]
    memory = MemoryStore(load, forecasts, scores_frame(days))
    morning = datetime.combine(TODAY, time(6, 15), UTC)
    memory.run_rows = [
        run_row(1, "ingest", morning - timedelta(days=3), trigger="manual",
                run_url=RUN_URL.format(1)),
        run_row(2, "ingest", morning - timedelta(days=2), run_url=RUN_URL.format(2),
                detail={"workflow": "daily"}),
        run_row(3, "evaluate", morning - timedelta(days=2, minutes=-2), "failed",
                run_url=RUN_URL.format(2), detail={"workflow": "daily", "error": "Boom: no"}),
        run_row(4, "ingest", morning, run_url=RUN_URL.format(3), detail={"workflow": "daily"}),
        run_row(5, "watchdog", morning + timedelta(hours=6), "failed", run_url=RUN_URL.format(4)),
        run_row(6, "train", morning - timedelta(days=1), run_url=RUN_URL.format(5),
                detail={"workflow": "train"}),
    ]  # fmt: skip
    memory.decision_rows = [
        {
            "decided_at": NOW - timedelta(days=2),
            "kind": "gate_passed",
            "model_version": "3",
            "features": "v2",
            "summary": "not_worse_than_champion: MAE 245.2 vs champion 293.8 MW",
            "detail": {"numbers": {"mae_model": 245.2}},
            "run_url": RUN_URL.format(5),
        },
        {
            "decided_at": NOW - timedelta(days=9),
            "kind": "gate_rejected",
            "model_version": None,
            "features": "v1.1",
            "summary": "calibrated_interval: P10-P90 coverage 0.680",
            "detail": {},
            "run_url": None,
        },
    ]
    return memory


@pytest.fixture
def service(store: MemoryStore) -> ForecastService:
    return ForecastService(store, None, SETTINGS, clock=lambda: NOW)


@pytest.fixture
def api(service: ForecastService) -> TestClient:
    return TestClient(create_app(service, SETTINGS))


def series(body: dict[str, Any], key: str) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in body["series"] if s["key"] == key)
    return found


# History


def test_history_15min_prefers_live_over_backtest(api: TestClient) -> None:
    body = api.get("/v1/history", params={"days": 7}).json()
    assert body["resolution"] == "15min"
    assert (body["start"], body["end"]) == (str(LAST - timedelta(days=6)), str(LAST))
    assert body["live_since"] == str(LIVE_FROM)
    assert len(body["timestamps"]) == 7 * 96
    gridcast = series(body, "gridcast")
    assert len(gridcast["p50"]) == len(gridcast["p10"]) == len(body["timestamps"])
    assert gridcast["peak"] is None
    days = {d["day"]: d for d in body["days"]}
    live, backtest = days[str(LIVE_FROM)], days[str(LIVE_FROM - timedelta(days=1))]
    assert live["gridcast"] == {"source": "model", "model_version": "v2", "backtest": False}
    assert backtest["gridcast"] == {"source": "backtest", "model_version": "v2", "backtest": True}
    first_live = body["timestamps"].index(
        local_day_bounds(LIVE_FROM)[0].astimezone(UTC).isoformat().replace("+00:00", "Z")
    )
    assert set(gridcast["p50"][:first_live]) == {9_000.0}
    assert set(gridcast["p50"][first_live:]) == {10_000.0}
    assert (live["mae"], live["coverage"], live["elia_mae"], live["naive_mae"]) == (
        250.0,
        0.8125,
        300.0,
        500.0,
    )
    measured = series(body, "measured")
    assert None not in measured["p50"]
    assert measured["p10"] is None
    assert series(body, "elia_day_ahead")["p90"] is not None
    assert series(body, "elia_week_ahead")["p10"] is None


def test_history_hour_and_day(api: TestClient) -> None:
    hourly = api.get("/v1/history", params={"days": 30}).json()
    assert hourly["resolution"] == "hour"
    assert len(hourly["timestamps"]) == 30 * 24

    daily = api.get("/v1/history", params={"days": 90, "resolution": "day"}).json()
    assert len(daily["timestamps"]) == 90
    assert daily["timestamps"][0] == "2025-08-31T22:00:00Z"  # local midnight, CEST
    measured = series(daily, "measured")
    assert all(p >= m for p, m in zip(measured["peak"], measured["p50"], strict=True))
    naive = series(daily, "naive")
    assert naive["p50"][:80] == [None] * 80
    assert naive["p50"][-1] == 8_000.0


def test_history_all_starts_at_the_first_forecast(api: TestClient) -> None:
    body = api.get("/v1/history", params={"resolution": "day"}).json()
    assert body["start"] == str(FIRST)
    assert len(body["days"]) == DAYS


def test_history_daylight_saving_day(api: TestClient, service: ForecastService) -> None:
    days = (LAST - DST_DAY).days + 1
    body = api.get("/v1/history", params={"days": days, "resolution": "hour"}).json()
    stamps = [datetime.fromisoformat(t) for t in body["timestamps"]]
    start, end = local_day_bounds(DST_DAY)
    assert sum(start <= t < end for t in stamps) == 25


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        ({"days": 15, "resolution": "15min"}, "at most 14 days"),
        ({"days": 93, "resolution": "hour"}, "at most 92 days"),
    ],
)
def test_history_refuses_too_many_steps(
    api: TestClient, params: dict[str, Any], detail: str
) -> None:
    response = api.get("/v1/history", params=params)
    assert response.status_code == 422
    assert detail in response.json()["detail"]


def test_gridcast_series_skips_incomplete_days() -> None:
    day = date(2025, 9, 10)
    index = pd.DataFrame(
        [
            (day, "model", "v2", 95, NOW),
            (day, "backtest", "v2", 96, NOW - timedelta(days=1)),
            (day, "naive", "weekly-v1", 96, NOW),
        ],
        columns=["target_day", "source", "model_version", "intervals", "issued_at"],
    )
    assert gridcast_series(index)[day].source == "backtest"


def test_elia_forecast_for_comparison(api: TestClient) -> None:
    body = api.get(f"/v1/forecasts/{LAST}/elia").json()
    assert (body["source"], body["model_version"], body["degraded"]) == ("elia", "day_ahead", False)
    assert len(body["intervals"]) == 96
    assert api.get("/v1/forecasts/tomorrow/elia").status_code == 404


# Quality per day


def test_daily_metrics(api: TestClient) -> None:
    body = api.get("/v1/metrics/daily", params={"days": 28}).json()
    assert (body["start"], body["end"]) == (str(LAST - timedelta(days=27)), str(LAST))
    assert len(body["days"]) == 28
    last = body["days"][-1]
    assert last["day_type"] in {"workday", "weekend", "holiday"}
    assert last["gridcast"]["source"] == "model"
    assert {(s["source"], s["model_version"]) for s in last["series"]} == {
        ("model", "v2"),
        ("elia", "day_ahead"),
        ("elia", "week_ahead"),
        ("naive", "weekly-v1"),
    }
    week_ahead = next(s for s in last["series"] if s["model_version"] == "week_ahead")
    assert week_ahead["coverage"] is None
    every = api.get("/v1/metrics/daily").json()
    assert every["start"] == str(FIRST)


# Operations


def test_runs_group_commands_by_workflow_run(api: TestClient) -> None:
    body = api.get("/v1/runs", params={"days": 30}).json()
    runs = body["runs"]
    assert [r["workflow"] for r in runs] == ["daily", "daily", "train", "daily", "watchdog"]
    failed = runs[1]
    assert failed["status"] == "failed"
    assert [s["command"] for s in failed["steps"]] == ["ingest", "evaluate"]
    assert failed["steps"][1]["error"] == "Boom"
    assert runs[0]["trigger"] == "manual"


@pytest.mark.parametrize(
    ("journalled", "shown"),
    [
        ("SourceUnavailableError: GET https://example.org failed",) * 2,
        ('OperationalError: connection to server at "10.0.0.4" failed', "OperationalError"),
        ("", None),
        (None, None),
    ],
)
def test_only_own_errors_are_published_in_full(journalled: str | None, shown: str | None) -> None:
    assert public_error(journalled) == shown


def test_local_runs_stay_apart() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    rows = [run_row(1, "ingest", now, trigger="local"), run_row(2, "naive", now, trigger="local")]
    assert [r.workflow for r in group_runs(rows)] == ["local", "local"]


def test_status(api: TestClient) -> None:
    body = api.get("/v1/status").json()
    assert body["today"] == str(TODAY)
    assert body["tomorrow"]["source"] == "model"
    assert body["serving_model"] is None
    assert body["live_since"] == str(LIVE_FROM)
    assert body["load_fresh"] is True  # measured up to local midnight, the cutoff
    # The manual run three days ago breaks the streak; the next scheduled one starts it.
    assert body["days_unattended"] == 2
    assert [r["workflow"] for r in body["last_runs"]] == ["daily", "train", "watchdog"]


def test_decisions(api: TestClient) -> None:
    body = api.get("/v1/decisions").json()
    assert [d["kind"] for d in body["decisions"]] == ["gate_passed", "gate_rejected"]
    assert api.get("/v1/decisions", params={"limit": 1}).json()["decisions"][0]["features"] == "v2"


# Backtest import


def test_backtest_days_keep_complete_days_only() -> None:
    first = date(2025, 10, 25)
    index = pd.DatetimeIndex([t for d in (first, DST_DAY) for t in day_intervals(d)])
    results = pd.DataFrame({"p10": 9_000.0, "p50": 9_500.0, "p90": 9_400.0}, index=index)
    results = results.drop(index[3])
    days = backtest_days(results)
    assert list(days) == [DST_DAY]
    assert len(days[DST_DAY]) == 100
    assert days[DST_DAY][0].p90 == 9_500.0  # quantiles kept ordered


# Snapshot export


def test_export_matches_the_live_api(
    tmp_path: Path, service: ForecastService, api: TestClient
) -> None:
    meta = export(service, SETTINGS, tmp_path)
    index = json.loads((tmp_path / INDEX_FILE).read_text())
    assert json.loads((tmp_path / META_FILE).read_text()) == meta
    assert "/v1/model" not in index  # no model in this service
    assert list(meta["missing"]) == ["/v1/forecasts/tomorrow/elia"]  # not published yet
    assert meta["files"] == len(index) >= 20
    for path, file in index.items():
        live = api.get(path)
        assert live.status_code == 200, path
        assert json.loads((tmp_path / file).read_text()) == live.json(), path


def test_export_writes_day_ahead_prices(
    tmp_path: Path, store: MemoryStore, make_client: Callable[[Handler], httpx.Client]
) -> None:
    # Saturday before the autumn clock change: tomorrow has 100 quarter hours.
    now = datetime(2025, 10, 25, 12, tzinfo=UTC)
    service = ForecastService(store, None, SETTINGS, clock=lambda: now)
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return json_response(energy_charts_body("2025-10-25_2025-10-26"))

    client = EnergyChartsClient(make_client(handler), "https://ec.test", clock=lambda: now)
    meta = export(service, SETTINGS, tmp_path, partial(client.prices, "BE"))

    assert seen == [{"bzn": "BE", "start": "2025-10-25", "end": "2025-10-26"}]
    index = json.loads((tmp_path / INDEX_FILE).read_text())
    assert index["/v1/prices/today"] == "prices/today.json"
    assert index["/v1/prices/tomorrow"] == "prices/tomorrow.json"
    assert not any(path.startswith("/v1/prices") for path in meta["missing"])
    today = json.loads((tmp_path / "prices" / "today.json").read_text())
    tomorrow = json.loads((tmp_path / "prices" / "tomorrow.json").read_text())
    assert set(today) == {"day", "zone", "unit", "source", "fetched_at", "timestamps", "price"}
    assert (today["day"], today["zone"], today["unit"]) == ("2025-10-25", "BE", "EUR/MWh")
    assert today["source"] == PRICE_SOURCE
    assert today["fetched_at"] == "2025-10-25T12:00:00Z"
    assert today["timestamps"][0] == "2025-10-24T22:00:00Z"
    assert len(today["price"]) == 96
    assert tomorrow["day"] == "2025-10-26"
    assert len(tomorrow["timestamps"]) == len(tomorrow["price"]) == 100


def test_export_lists_prices_it_could_not_get(tmp_path: Path, service: ForecastService) -> None:
    today = service.today()
    only_today = PriceSeries("BE", NOW, tuple(PricePoint(t, 80.0) for t in day_intervals(today)))
    meta = export(service, SETTINGS, tmp_path, lambda first, last: only_today)
    index = json.loads((tmp_path / INDEX_FILE).read_text())
    assert "/v1/prices/today" in index
    assert "/v1/prices/tomorrow" not in index
    assert "not published yet" in meta["missing"]["/v1/prices/tomorrow"]

    calls: list[date] = []

    def down(first: date, last: date) -> PriceSeries:
        calls.append(first)
        raise SourceUnavailableError("GET https://api.energy-charts.info/price failed")

    meta = export(service, SETTINGS, tmp_path / "down", down)
    assert calls == [today]  # one request, not one per day
    assert {p: r for p, r in meta["missing"].items() if p.startswith("/v1/prices")} == {
        "/v1/prices/today": "GET https://api.energy-charts.info/price failed",
        "/v1/prices/tomorrow": "GET https://api.energy-charts.info/price failed",
    }
