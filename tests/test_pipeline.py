"""Daily cycle end to end on recorded Elia responses and a real PostgreSQL."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, func, select, update

from gridcast import cli
from gridcast.data import cli as data_cli
from gridcast.data.baseline import NAIVE_SOURCE, NAIVE_VERSION
from gridcast.data.evaluation import evaluate
from gridcast.data.ingest import history_windows, ingest
from gridcast.data.monitoring import daily_report, watchdog
from gridcast.data.weather import archive_day_ahead, archive_weather
from gridcast.data.weather_history import LEAD_SUFFIX
from gridcast.domain.weather import POINTS, VARIABLES, known_at
from gridcast.errors import DataValidationError, SourceUnavailableError
from gridcast.settings import Settings, get_settings
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient
from gridcast.storage import repository
from gridcast.storage.models import ForecastScore, GridLoad, PipelineRun
from gridcast.storage.rawstore import LocalRawStore
from tests.conftest import Handler, elia_handler, elia_records, json_response, open_meteo_body

# Recorded on 2026-12-07 19:25 UTC; the next morning's run is simulated at 07:30 UTC.
EVENING = datetime(2026, 12, 7, 19, 30, tzinfo=UTC)
ODS001 = elia_records("ods001_2026-11-23_2026-12-07")
ODS002 = elia_records("ods002_2026-12-07")
MakeClient = Callable[[Handler], httpx.Client]


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        database_url=database_url,
        raw_store_url=str(tmp_path / "raw"),
        history_start=date(2026, 11, 23),
        ingest_chunk_days=7,
        naive_band_days=7,
    )


def elia(make_client: MakeClient, calls: list[str] | None = None) -> EliaClient:
    return EliaClient(make_client(elia_handler(ODS001, ODS002, calls)), "https://elia.test/d")


def test_history_windows_resume_from_latest_stored(settings: Settings) -> None:
    latest = datetime(2026, 11, 30, 12, tzinfo=UTC)
    windows = history_windows(settings, latest, EVENING)
    assert windows[0][0] == datetime(2026, 11, 29, 23, tzinfo=UTC)
    assert windows[-1][1] == datetime(2026, 12, 6, 23, tzinfo=UTC)


def test_ingest_fills_empty_database_then_is_idempotent(
    engine: Engine, settings: Settings, make_client: MakeClient, tmp_path: Path
) -> None:
    store = LocalRawStore(tmp_path / "raw")
    calls: list[str] = []
    with engine.connect() as conn:
        first = ingest(settings, conn, elia(make_client, calls), store, EVENING)
        again = ingest(settings, conn, elia(make_client), store, EVENING + timedelta(minutes=5))

    assert calls == ["ods001", "ods001", "ods002"]  # two 7-day chunks of history
    assert [r.rows for r in first] == [7 * 96, 7 * 96, 7 * 96]
    assert sum(r.inserted for r in first) == 21 * 96
    assert all(r.inserted == r.updated == 0 for r in again)
    assert len(list((tmp_path / "raw" / "elia").rglob("*.json"))) == 5


def test_invalid_slice_is_kept_raw_but_not_stored(
    engine: Engine, settings: Settings, make_client: MakeClient, tmp_path: Path
) -> None:
    broken = [dict(r) for r in ODS001]
    broken[50]["totalload"] = -1.0
    client = EliaClient(make_client(elia_handler(broken, ODS002)), "https://elia.test/d")
    with engine.connect() as conn, pytest.raises(DataValidationError, match="load_mw"):
        ingest(settings, conn, client, LocalRawStore(tmp_path / "raw"), EVENING)
    with engine.connect() as conn:
        assert repository.latest_measured(conn) is None
    assert len(list((tmp_path / "raw").rglob("*.json"))) == 1


def weather_client(make_client: MakeClient, settings: Settings) -> OpenMeteoClient:
    def handler(request: httpx.Request) -> httpx.Response:
        start = date.fromisoformat(request.url.params["start_date"])
        return json_response(open_meteo_body(start, 3, settings.weather_variables))

    return OpenMeteoClient(make_client(handler), 50.85, 4.35)


def test_weather_is_archived_once_per_day(
    engine: Engine, settings: Settings, make_client: MakeClient, tmp_path: Path
) -> None:
    store = LocalRawStore(tmp_path / "raw")
    client = weather_client(make_client, settings)
    with engine.connect() as conn:
        first = archive_weather(settings, conn, client, store, EVENING)
        again = archive_weather(settings, conn, client, store, EVENING + timedelta(hours=1))
    assert first.rows == 72 * len(settings.weather_variables)
    assert again.skipped
    raw = json.loads(next((tmp_path / "raw" / "open-meteo").rglob("*.json")).read_text())
    assert raw["hourly"]["time"][0] == "2026-12-07T00:00"


def test_weather_with_missing_variable_fails(
    engine: Engine, settings: Settings, make_client: MakeClient, tmp_path: Path
) -> None:
    body = open_meteo_body(date(2026, 12, 7), 3, ("temperature_2m",))
    client = OpenMeteoClient(make_client(lambda _: json_response(body)), 0, 0)
    with engine.connect() as conn, pytest.raises(SourceUnavailableError, match="apparent"):
        archive_weather(settings, conn, client, LocalRawStore(tmp_path), EVENING)


DAY_AHEAD_VARIABLES = tuple(f"{name}{LEAD_SUFFIX}" for name in VARIABLES)


def day_ahead_body(request: httpx.Request) -> dict[str, Any]:
    start = date.fromisoformat(request.url.params["start_date"])
    end = date.fromisoformat(request.url.params["end_date"])
    return open_meteo_body(start, (end - start).days + 1, DAY_AHEAD_VARIABLES)


def constant_day_ahead(request: httpx.Request, value: float | None) -> dict[str, Any]:
    body = day_ahead_body(request)
    for name in DAY_AHEAD_VARIABLES:
        body["hourly"][name] = [value] * len(body["hourly"]["time"])
    return body


def test_day_ahead_weather_keeps_the_first_fetch(
    engine: Engine, settings: Settings, make_client: MakeClient, tmp_path: Path
) -> None:
    store = LocalRawStore(tmp_path / "raw")
    values: list[float | None] = [None, 1.0, 2.0]
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["latitude"])
        return json_response(constant_day_ahead(request, values[0]))

    http = make_client(handler)
    morning = datetime(2026, 12, 7, 6, 15, tzinfo=UTC)
    with engine.connect() as conn:
        for moment in (morning, morning + timedelta(hours=4), morning + timedelta(days=1)):
            result = archive_day_ahead(settings, conn, http, store, moment)
            values.pop(0)
        rows = repository.read_day_ahead_weather(
            conn, datetime(2026, 12, 8, tzinfo=UTC), datetime(2026, 12, 9, tzinfo=UTC)
        )
    assert len(calls) == 3 * len(POINTS)
    assert result.last == "2026-12-09"
    assert set(rows["variable"]) == set(VARIABLES.values())
    assert (rows["value"] == 1.0).all()  # nulls of the first fetch filled once, never replaced
    known = known_at(rows, datetime(2026, 12, 7, 8, tzinfo=UTC))
    assert known.empty or known.isna().all().all()  # filled after the issue time
    assert len(known_at(rows, datetime(2026, 12, 9, tzinfo=UTC))) == 24


@pytest.fixture
def cli_env(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, engine: Engine, make_client: MakeClient
) -> Iterator[list[datetime]]:
    """CLI wired to the test database, recorded Elia, synthetic Open-Meteo and a set clock."""
    clock = [EVENING]
    elia_routes = elia_handler(ODS001, ODS002)

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "previous-runs-api.open-meteo.com":
            return json_response(day_ahead_body(request))
        if request.url.host == "api.open-meteo.com":
            start = date.fromisoformat(request.url.params["start_date"])
            return json_response(open_meteo_body(start, 3, settings.weather_variables))
        return elia_routes(request)

    monkeypatch.setattr(data_cli, "http_client", lambda _: make_client(route))
    monkeypatch.setattr(data_cli, "now", lambda: clock[0])
    monkeypatch.setattr(data_cli, "get_settings", lambda: settings)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    yield clock
    get_settings.cache_clear()


def run_cli(*args: str) -> int:
    return cli.main(list(args))


def output(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_daily_cycle_through_cli(
    cli_env: list[datetime], engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli("ingest") == 0
    cli_env[0] = datetime(2026, 12, 7, 6, 15, tzinfo=UTC)  # weather runs before the issue time
    assert run_cli("weather") == 0
    cli_env[0] = EVENING
    capsys.readouterr()

    # Backfill naive forecasts for scored days, then tomorrow's.
    for day in ("2026-12-05", "2026-12-06"):
        assert run_cli("naive", "--day", day) == 0
    assert run_cli("naive") == 0
    assert output(capsys)[-1] == {"target_day": "2026-12-08", "intervals": 96, "skipped": False}
    assert run_cli("naive") == 0
    assert output(capsys) == [{"target_day": "2026-12-08", "skipped": True}]

    assert run_cli("evaluate") == 0
    scores = output(capsys)
    assert {(s["target_day"], s["source"], s["model_version"]) for s in scores} == {
        (day, source, version)
        for day in ("2026-12-05", "2026-12-06")
        for source, version in (
            (NAIVE_SOURCE, NAIVE_VERSION),
            ("elia", "day_ahead"),
            ("elia", "week_ahead"),
        )
    }
    assert all(s["mae"] > 0 for s in scores)
    assert all(s["load_updated_at"] is not None for s in scores)
    assert run_cli("evaluate") == 0
    assert output(capsys) == []

    # A later correction of the measured load does not rescore the day.
    with engine.begin() as conn:
        conn.execute(
            update(GridLoad)
            .where(GridLoad.interval_start >= datetime(2026, 12, 5, 23, tzinfo=UTC))
            .where(GridLoad.interval_start < datetime(2026, 12, 6, 23, tzinfo=UTC))
            .values(load_mw=GridLoad.load_mw + 500, updated_at=func.now())
        )
    assert run_cli("evaluate") == 0
    assert output(capsys) == []
    with engine.connect() as conn:
        kept = conn.execute(
            select(ForecastScore.mae, ForecastScore.load_updated_at).where(
                ForecastScore.target_day == date(2026, 12, 6),
                ForecastScore.source == NAIVE_SOURCE,
            )
        ).one()
        corrected = conn.scalar(select(func.max(GridLoad.updated_at)))
    first = next(
        s for s in scores if s["target_day"] == "2026-12-06" and s["source"] == NAIVE_SOURCE
    )
    assert kept.mae == pytest.approx(first["mae"])
    assert kept.load_updated_at < corrected

    assert run_cli("report") == 0
    report = capsys.readouterr().out
    assert "Forecast for 2026-12-08: `naive/weekly-v1`, 96 intervals" in report
    assert "| 2026-12-06 | naive/weekly-v1 |" in report

    assert run_cli("watchdog") == 0
    assert all(check["ok"] for check in output(capsys))

    with engine.connect() as conn:
        runs = conn.execute(select(PipelineRun.command, PipelineRun.trigger)).all()
    assert ("ingest", "schedule") in runs
    assert ("watchdog", "schedule") in runs
    assert len(runs) == 10


def test_failures_are_recorded_and_reported(
    cli_env: list[datetime], engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli("naive") == 1  # no history yet
    assert "InsufficientDataError" in capsys.readouterr().err
    with engine.connect() as conn:
        last = repository.last_run(conn, "naive")
    assert last is not None
    assert last["status"] == "failed"
    assert last["target_day"] == date(2026, 12, 8)

    assert run_cli("watchdog") == 1
    checks = {c["name"]: c["ok"] for c in output(capsys)}
    assert checks == {
        "forecast_tomorrow": False,
        "load_fresh": False,
        "weather_archived": False,
        "day_ahead_weather": False,
        "daily_runs_ok": False,
    }
    assert run_cli("report") == 0
    report = capsys.readouterr().out
    assert "No load stored" in report
    assert "**No forecast for 2026-12-08**" in report
    assert "No scored days yet." in report


def test_morning_after_missing_evening_run_flags_stale_load(
    cli_env: list[datetime], engine: Engine, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli("ingest") == 0
    cli_env[0] = EVENING + timedelta(days=1, hours=12)  # recorded data stops on 7 December
    with engine.connect() as conn:
        checks = {c.name: c.ok for c in watchdog(settings, conn, cli_env[0])}
        assert evaluate(conn, cli_env[0]) == []
        assert "Latest measured load: 2026-12-07 18:45 UTC" in daily_report(conn, cli_env[0])
    assert checks["load_fresh"] is False
