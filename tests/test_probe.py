from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from gridcast.domain.contract import ForecastRun
from gridcast.probe import run_probe
from gridcast.settings import Settings
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient
from tests.conftest import Handler, json_response

NOW = datetime(2026, 12, 7, 8, 5, tzinfo=UTC)
RUN = ForecastRun.issued_on(NOW)


def healthy(request: httpx.Request) -> httpx.Response:
    url = request.url
    if url.path.endswith("/ods001/records"):
        last = RUN.data_cutoff - timedelta(minutes=15)
        return json_response({"results": [{"datetime": last.isoformat()}]})
    if url.path.endswith("/ods002/records"):
        return json_response({"results": [{"datetime": t.isoformat()} for t in RUN.intervals]})
    if url.host.startswith("previous-runs"):
        return json_response(
            {
                "hourly": {
                    "time": [str(h) for h in range(24)],
                    "temperature_2m_previous_day1": [1.0] * 24,
                }
            }
        )
    start = RUN.intervals[0].replace(minute=0)
    hours = [start + timedelta(hours=h) for h in range(48)]
    return json_response(
        {
            "hourly": {
                "time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
                "temperature_2m": [5.0] * 48,
            }
        }
    )


def probe(handler: Handler, make_client: Callable[[Handler], httpx.Client]) -> dict[str, bool]:
    settings = Settings()
    client = make_client(handler)
    checks = run_probe(
        settings,
        EliaClient(client, str(settings.elia_base_url)),
        OpenMeteoClient(client, 50.85, 4.35),
        NOW,
    )
    return {c.name: c.ok for c in checks}


def test_all_checks_pass(make_client: Callable[[Handler], httpx.Client]) -> None:
    assert probe(healthy, make_client) == {
        "elia_history_complete": True,
        "elia_week_ahead_ready": True,
        "open_meteo_forecast_ready": True,
        "open_meteo_day_ahead_archive": True,
    }


def test_stale_history_fails(make_client: Callable[[Handler], httpx.Client]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/ods001/records"):
            stale = RUN.data_cutoff - timedelta(hours=14)
            return json_response({"results": [{"datetime": stale.isoformat()}]})
        return healthy(request)

    assert not probe(handler, make_client)["elia_history_complete"]


@pytest.mark.parametrize("dataset", ["ods002", "previous-runs", "//api.open-meteo"])
def test_partial_data_fails_only_that_check(
    make_client: Callable[[Handler], httpx.Client], dataset: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        response = healthy(request)
        if dataset in str(request.url):
            body = response.json()
            if "results" in body:
                body["results"] = body["results"][:-1]
            else:
                key = next(k for k in body["hourly"] if k != "time")
                body["hourly"][key][-30:] = [None] * 30
            return json_response(body)
        return response

    results = probe(handler, make_client)
    assert sum(not ok for ok in results.values()) == 1


def test_unreachable_source_is_reported(make_client: Callable[[Handler], httpx.Client]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if "elia" in str(request.url) else healthy(request)

    results = probe(handler, make_client)
    assert not results["elia_history_complete"]
    assert not results["elia_week_ahead_ready"]
    assert results["open_meteo_forecast_ready"]
