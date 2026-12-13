"""Site endpoints and commands on a real PostgreSQL: backtest import, journal, export."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from gridcast import cli
from gridcast.api import cli as api_cli
from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.api.store import SqlStore
from gridcast.data import cli as data_cli
from gridcast.domain.contract import TIMEZONE, day_intervals
from gridcast.modeling.commands import GATE_FILE, RESULTS_FILE, SCORES_FILE
from gridcast.settings import Settings, get_settings
from gridcast.storage import repository
from gridcast.storage.runs import record
from tests.api_support import flat_forecast, grid_load

FIRST = date(2025, 9, 1)
DAYS = 40
LAST = FIRST + timedelta(days=DAYS - 1)
TODAY = LAST + timedelta(days=1)
NOW = datetime.combine(TODAY, time(9, 0), TIMEZONE).astimezone(UTC)
RUN = "https://github.com/MarkLenis/GridCast/actions/runs/42"


@pytest.fixture
def cli_db(monkeypatch: pytest.MonkeyPatch, engine: Engine, database_url: str) -> Iterator[Engine]:
    """CLI wired to the test database, with grid load filled and a set clock."""
    monkeypatch.setenv("GRIDCAST_DATABASE_URL", database_url)
    monkeypatch.setattr(data_cli, "now", lambda: NOW)
    get_settings.cache_clear()
    with engine.begin() as conn:
        repository.upsert_load(conn, grid_load(FIRST, DAYS).reset_index(), "ods001")
    yield engine
    get_settings.cache_clear()


def run_cli(*args: str) -> int:
    return cli.main(list(args))


def lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def backtest_results(days: list[date]) -> pd.DataFrame:
    index = pd.DatetimeIndex([t for day in days for t in day_intervals(day)])
    return pd.DataFrame({"p10": 9_000.0, "p50": 10_000.0, "p90": 11_000.0}, index=index)


def test_backtest_import_is_scored_and_shown(
    cli_db: Engine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    days = [FIRST + timedelta(days=offset) for offset in range(DAYS)]
    backtest_results(days).to_parquet(tmp_path / RESULTS_FILE)
    assert run_cli("backtest-import", "--results", str(tmp_path), "--model-version", "v2") == 0
    assert lines(capsys) == [
        {"model_version": "v2", "days": DAYS, "first": str(FIRST), "last": str(LAST)}
    ]
    assert run_cli("backtest-import", "--results", str(tmp_path), "--model-version", "v2") == 0
    assert lines(capsys)[0]["days"] == 0  # written once

    with cli_db.begin() as conn:  # the daily cycle started on the last day
        repository.insert_forecast(
            conn,
            source="model",
            model_version="v2",
            target_day=LAST,
            issued_at=NOW - timedelta(days=2),
            data_cutoff=NOW - timedelta(days=2),
            rows=flat_forecast(LAST, "model", "v2", NOW).rows,
        )
    assert run_cli("evaluate") == 0
    scored = {(s["source"], s["model_version"]) for s in lines(capsys)}
    assert ("backtest", "v2") in scored

    service = ForecastService(SqlStore(cli_db), None, Settings(), clock=lambda: NOW)
    api = TestClient(create_app(service, Settings(api_key=None)))
    body = api.get("/v1/history", params={"days": 3}).json()
    assert body["live_since"] == str(LAST)
    refs = [d["gridcast"]["source"] for d in body["days"]]
    assert refs == ["backtest", "backtest", "model"]
    assert all(d["mae"] is not None for d in body["days"])
    daily = api.get("/v1/metrics/daily").json()
    assert daily["start"] == str(FIRST)
    assert daily["days"][-1]["gridcast"]["source"] == "model"


def write_evaluation(folder: Path, passed: bool) -> Path:
    folder.mkdir()
    checks = [
        {"name": "sane_output", "ok": True, "detail": "364 complete days"},
        {"name": "calibrated_interval", "ok": passed, "detail": "P10-P90 coverage 0.680"},
        {
            "name": "not_worse_than_champion",
            "ok": True,
            "detail": "MAE 245.2 vs champion 293.8 MW on 364 days, limit 296.8",
        },
    ]
    gate = {"passed": passed, "kind": "new_version", "features": "v2", "checks": checks}
    gate |= {"champion_features": "v1.1", "mae_tolerance": 0.01, "shadow": "required"}
    (folder / GATE_FILE).write_text(json.dumps(gate))
    scores = {"feature_set": "v2", "end": "2026-12-06", "weeks": 52}
    scores["slices"] = {"all": {"mae_model": 245.21, "skill_naive": 0.47, "coverage_model": 0.8}}
    (folder / SCORES_FILE).write_text(json.dumps(scores))
    return folder


def test_journal_records_decisions_and_runs(
    cli_db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("GITHUB_WORKFLOW", "train")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "MarkLenis/GridCast")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    rejected = write_evaluation(tmp_path / "rejected", passed=False)
    passed = write_evaluation(tmp_path / "passed", passed=True)
    assert run_cli("journal", "gate", "--evaluation", str(rejected)) == 0
    assert run_cli("journal", "gate", "--evaluation", str(passed), "--model-version", "3") == 0
    assert run_cli("journal", "decision", "--kind", "promoted", "--model-version", "3",
                   "--features", "v2", "--summary", "canary held for 24 h") == 0  # fmt: skip
    assert run_cli("journal", "run", "--command", "train", "--status", "ok") == 0
    # A redeploy of the same model is no new promotion.
    assert run_cli("journal", "decision", "--kind", "promoted", "--model-version", "3",
                   "--summary", "again", "--if-changed") == 0  # fmt: skip

    with cli_db.connect() as conn:
        decisions = repository.read_decisions(conn, 10)
        runs = repository.read_runs(conn, NOW - timedelta(days=1))
    assert [d["kind"] for d in decisions] == ["promoted", "gate_passed", "gate_rejected"]
    gate = decisions[1]
    assert gate["summary"] == (
        "not_worse_than_champion: MAE 245.2 vs champion 293.8 MW on 364 days, limit 296.8"
    )
    assert decisions[2]["summary"] == "calibrated_interval: P10-P90 coverage 0.680"
    assert gate["detail"]["numbers"]["mae_model"] == 245.21
    assert (gate["model_version"], gate["features"], gate["run_url"]) == ("3", "v2", RUN)
    (train,) = runs
    assert (train["command"], train["status"], train["detail"]) == (
        "train",
        "ok",
        {"workflow": "train"},
    )


def test_status_and_runs_from_the_journal(cli_db: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "MarkLenis/GridCast")
    monkeypatch.setenv("GITHUB_WORKFLOW", "daily")
    for days_ago, event, run_id in ((5, "workflow_dispatch", "1"), (3, "schedule", "2")):
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        monkeypatch.setenv("GITHUB_RUN_ID", run_id)
        for command in ("ingest", "evaluate"):
            record(cli_db, command, "ok", NOW - timedelta(days=days_ago), {})
    service = ForecastService(SqlStore(cli_db), None, Settings(), clock=lambda: NOW)
    api = TestClient(create_app(service, Settings(api_key=None)))
    runs = api.get("/v1/runs").json()["runs"]
    assert [(r["trigger"], len(r["steps"])) for r in runs] == [("manual", 2), ("schedule", 2)]
    status = api.get("/v1/status").json()
    assert status["days_unattended"] == 3
    assert status["latest_measured"] is not None
    assert status["tomorrow"] is None


def test_site_export_command(
    cli_db: Engine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prices: list[httpx.URL] = []

    def nothing_published(request: httpx.Request) -> httpx.Response:
        prices.append(request.url)
        return httpx.Response(404, content=b"no content available")

    transport = httpx.MockTransport(nothing_published)
    monkeypatch.setattr(api_cli, "http_client", lambda _: httpx.Client(transport=transport))
    out = tmp_path / "data"
    assert run_cli("site-export", "--out", str(out)) == 0
    meta = json.loads(capsys.readouterr().out)
    index = json.loads((out / "index.json").read_text())
    assert meta["files"] == len(index)
    # The synthetic load ended long before today: no forecast is possible, and the
    # snapshot leaves it out the way the API answers it, with a 503.
    assert "/v1/forecasts/tomorrow" in meta["missing"]
    assert "/v1/forecasts/tomorrow" not in index
    assert (out / "history" / "7d.json").is_file()
    assert [(url.host, url.params["bzn"]) for url in prices] == [("api.energy-charts.info", "BE")]
    assert "not published yet" in meta["missing"]["/v1/prices/tomorrow"]
    assert "/v1/prices/today" in meta["missing"]


def test_openapi_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_cli("openapi") == 0
    paths = json.loads(capsys.readouterr().out)["paths"]
    assert "/v1/history" in paths
