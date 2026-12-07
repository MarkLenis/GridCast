from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx
import pytest

from gridcast.errors import SourceUnavailableError
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient
from tests.conftest import Handler, json_response

MakeClient = Callable[[Handler], httpx.Client]
BASE = "https://elia.test/datasets"


def test_elia_records_sends_query(make_client: MakeClient) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return json_response({"total_count": 1, "results": [{"datetime": "x"}]})

    rows = EliaClient(make_client(handler), BASE + "/").records(
        "ods001", where="totalload is not null", select="datetime", limit=5
    )

    assert rows == [{"datetime": "x"}]
    url = seen[0].url
    assert url.path == "/datasets/ods001/records"
    assert url.params["where"] == "totalload is not null"
    assert url.params["select"] == "datetime"
    assert url.params["limit"] == "5"


def test_elia_latest(make_client: MakeClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["order_by"] == "datetime desc"
        return json_response({"results": [{"datetime": "2026-12-07T09:00:00+00:00"}]})

    latest = EliaClient(make_client(handler), BASE).latest("ods001", "totalload")
    assert latest == datetime(2026, 12, 7, 9, tzinfo=UTC)


def test_elia_latest_empty(make_client: MakeClient) -> None:
    client = make_client(lambda _: json_response({"results": []}))
    assert EliaClient(client, BASE).latest("ods001", "totalload") is None


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503),
        httpx.Response(200, content=b"not json"),
        json_response({"error_code": "x"}),
    ],
)
def test_elia_failures_are_named(make_client: MakeClient, response: httpx.Response) -> None:
    with pytest.raises(SourceUnavailableError):
        EliaClient(make_client(lambda _: response), BASE).records("ods001")


def test_network_error_is_named(make_client: MakeClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(SourceUnavailableError, match="down"):
        EliaClient(make_client(handler), BASE).records("ods001")


def test_open_meteo_hourly(make_client: MakeClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["hourly"] == "a,b"
        assert params["start_date"] == "2026-12-07"
        assert params["timezone"] == "UTC"
        return json_response({"hourly": {"time": ["t"], "a": [1.0], "b": [None]}})

    series = OpenMeteoClient(make_client(handler), 50.85, 4.35).hourly(
        "https://meteo.test/v1/forecast", ["a", "b"], date(2026, 12, 7), date(2026, 12, 8)
    )
    assert series == {"time": ["t"], "a": [1.0], "b": [None]}


def test_open_meteo_error_body(make_client: MakeClient) -> None:
    client = make_client(lambda _: json_response({"error": True, "reason": "bad"}, status=200))
    with pytest.raises(SourceUnavailableError):
        OpenMeteoClient(client, 0, 0).hourly(
            "https://meteo.test", ["a"], date(2026, 1, 1), date(2026, 1, 1)
        )
