"""Day-ahead weather history: download with cache, snapshot and history with weather."""

import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

from gridcast import cli
from gridcast.data import weather_history
from gridcast.data.weather_history import LEAD_SUFFIX, read_weather
from gridcast.domain.weather import POINTS, VARIABLES
from gridcast.errors import InsufficientDataError, SourceUnavailableError
from gridcast.modeling.history import WEATHER_COLUMNS, history_weather, read_history
from gridcast.pipeline import snapshot
from gridcast.settings import get_settings
from tests.conftest import json_response, open_meteo_body
from tests.synthetic import synthetic_raw

URL = "https://previous-runs.test/v1/forecast"
ARCHIVE_URL = "https://archive.test/v1/archive"
TODAY = date(2026, 12, 7)
NAMES = tuple(f"{name}{LEAD_SUFFIX}" for name in VARIABLES)


def body_for(request: httpx.Request) -> dict[str, object]:
    """Temperature is the latitude for forecasts and minus the latitude for the reanalysis."""
    start = date.fromisoformat(request.url.params["start_date"])
    end = date.fromisoformat(request.url.params["end_date"])
    reanalysis = request.url.host == "archive.test"
    names = tuple(VARIABLES) if reanalysis else NAMES
    body = open_meteo_body(start, (end - start).days + 1, names)
    latitude = float(request.url.params["latitude"])
    hourly = body["hourly"]
    assert isinstance(hourly, dict)
    hourly[names[0]] = [-latitude if reanalysis else latitude] * len(hourly["time"])
    return body


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(weather_history, "_sleep", lambda _: None)


def test_history_is_national_and_cached(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["start_date"])
        assert set(request.url.params["hourly"].split(",")) == set(NAMES)
        return json_response(body_for(request))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    start = date(2025, 12, 30)
    frame = weather_history.weather_history(http, URL, None, start, TODAY, tmp_path, TODAY)
    assert list(frame.columns) == sorted(VARIABLES.values())
    assert len(frame) == 24 * ((TODAY - start).days + 1)
    weights = np.array([w for _, _, w in POINTS.values()])
    latitudes = np.array([lat for lat, _, _ in POINTS.values()])
    assert frame["temperature"].iloc[0] == pytest.approx(np.average(latitudes, weights=weights))
    assert len(calls) == 2 * len(POINTS)  # 2025 and 2026 for each point

    calls.clear()
    weather_history.weather_history(http, URL, None, start, TODAY, tmp_path, TODAY)
    assert calls == ["2026-01-01"] * len(POINTS)  # the past year comes from the cache
    assert len(list(tmp_path.rglob("*.json"))) == len(POINTS)


def test_rate_limit_is_retried_then_fails(tmp_path: Path) -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(429, json={"reason": "Minutely API request limit exceeded"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceUnavailableError):
        weather_history.weather_history(http, URL, None, TODAY, TODAY, tmp_path, TODAY)
    assert len(attempts) == 3 * (len(weather_history.RETRY_PAUSES) + 1)  # 3 tries per get_json


def test_missing_variable_is_an_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = body_for(request)
        hourly = body["hourly"]
        assert isinstance(hourly, dict)
        del hourly["cloud_cover" + LEAD_SUFFIX]
        return json_response(body)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceUnavailableError, match="cloud_cover"):
        weather_history.weather_history(http, URL, None, TODAY, TODAY, tmp_path, TODAY)


def test_reanalysis_fills_the_years_before_the_forecast_archive(tmp_path: Path) -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        assert request.url.params["start_date"] >= "2024-01-01"
        return json_response(body_for(request))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    switch = weather_history.DAY_AHEAD_FROM
    start = switch - timedelta(days=3)
    frame = weather_history.weather_history(
        http, URL, ARCHIVE_URL, start, switch + timedelta(days=2), tmp_path, TODAY
    )
    assert len(frame) == 24 * 6
    before = frame.index < pd.Timestamp(switch, tz="UTC")
    assert (frame.loc[before, "temperature"] < 0).all()
    assert (frame.loc[~before, "temperature"] > 0).all()
    assert hosts.count("archive.test") == len(POINTS)


def hourly_weather(first: date, days: int) -> pd.DataFrame:
    index = pd.date_range(
        pd.Timestamp(first, tz="UTC") - timedelta(hours=1),
        periods=24 * days + 2,
        freq="1h",
        name="valid_at",
    )
    return pd.DataFrame(
        {"temperature": 10.0, "solar": 100.0, "cloud_cover": 50.0, "wind_speed": 5.0},
        index=index,
    )


def test_history_and_snapshot_with_weather(tmp_path: Path) -> None:
    first = date(2026, 1, 1)
    export = tmp_path / "ods001.csv"
    synthetic_raw(first, 30).to_csv(export, index=False)
    weather_file = tmp_path / "weather.parquet"
    hourly = hourly_weather(first + timedelta(days=10), 5)
    hourly.to_parquet(weather_file)

    history = read_history(export, read_weather(weather_file))
    weather = history_weather(history)
    assert weather is not None
    assert list(weather.columns) == list(WEATHER_COLUMNS)
    assert weather["temperature"].notna().sum() == 4 * (len(hourly) - 1) + 1  # between stamps
    assert history_weather(read_history(export)) is None

    written = snapshot.write_snapshot(
        snapshot.from_export(export), tmp_path / "snapshot.parquet", read_weather(weather_file)
    )
    pd.testing.assert_frame_equal(read_history(written.path), history, check_index_type=False)
    plain = snapshot.write_snapshot(snapshot.from_export(export), tmp_path / "plain.parquet")
    assert plain.version != written.version


def test_weather_set_without_weather_is_refused(tmp_path: Path) -> None:
    export = tmp_path / "ods001.csv"
    synthetic_raw(date(2026, 1, 1), 60).to_csv(export, index=False)
    with pytest.raises(InsufficientDataError, match="needs weather"):
        cli.main(["backtest", "--history", str(export), "--features", "v2", "--weeks", "1"])


def test_weather_history_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real_client = httpx.Client

    def fake_client(**kwargs: object) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(lambda r: json_response(body_for(r))))

    monkeypatch.setattr(httpx, "Client", fake_client)
    get_settings.cache_clear()
    out = tmp_path / "weather.parquet"
    args = ["weather-history", "--out", str(out), "--cache", str(tmp_path / "cache")]
    assert cli.main([*args, "--start", "2026-12-01", "--end", "2026-12-02"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["hours"] == 48
    assert len(pd.read_parquet(out)) == 48
