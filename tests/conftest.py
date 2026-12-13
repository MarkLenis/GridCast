import gzip
import json
import os
import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, create_engine, text

from gridcast.sources import http
from gridcast.storage import db

Handler = Callable[[httpx.Request], httpx.Response]
FIXTURES = Path(__file__).with_name("fixtures")
TEST_DATABASE_URL = os.environ.get("GRIDCAST_TEST_DATABASE_URL")


def json_response(body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body).encode())


def elia_records(name: str) -> list[dict[str, Any]]:
    """Elia export responses recorded on 2026-12-07 around 19:25 UTC."""
    with gzip.open(FIXTURES / f"elia_{name}.json.gz", "rt") as file:
        records: list[dict[str, Any]] = json.load(file)
    return records


def energy_charts_body(days: str) -> dict[str, Any]:
    """Energy-Charts /price?bzn=BE answers recorded on 2026-12-13 around 03:40 UTC, named by
    start_end; 2026-12-13_2026-12-14 holds today only, as tomorrow was not published yet."""
    with gzip.open(FIXTURES / f"energy_charts_be_{days}.json.gz", "rt") as file:
        body: dict[str, Any] = json.load(file)
    return body


def elia_handler(
    ods001: list[dict[str, Any]], ods002: list[dict[str, Any]], calls: list[str] | None = None
) -> Handler:
    """Serve recorded exports, applying the `datetime >= ... and datetime < ...` filter."""

    def handler(request: httpx.Request) -> httpx.Response:
        dataset = request.url.path.split("/")[-3]
        if calls is not None:
            calls.append(dataset)
        records = ods001 if dataset == "ods001" else ods002
        bounds = re.findall(r"'([^']+)'", request.url.params.get("where", ""))
        if bounds:
            low, high = (datetime.fromisoformat(b) for b in bounds)
            records = [r for r in records if low <= datetime.fromisoformat(r["datetime"]) < high]
        return json_response(records)

    return handler


def open_meteo_body(start: date, days: int, variables: tuple[str, ...]) -> dict[str, Any]:
    """Response in the Open-Meteo forecast API format (hourly, timezone=UTC)."""
    hours = [
        datetime.combine(start, datetime.min.time()) + timedelta(hours=h) for h in range(24 * days)
    ]
    return {
        "latitude": 50.86,
        "longitude": 4.36,
        "generationtime_ms": 0.1,
        "utc_offset_seconds": 0,
        "timezone": "GMT",
        "timezone_abbreviation": "GMT",
        "elevation": 28.0,
        "hourly_units": {"time": "iso8601", **{v: "unit" for v in variables}},
        "hourly": {
            "time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
            **{v: [round(5.0 + i % 24 / 4, 1) for i in range(len(hours))] for v in variables},
        },
    }


@pytest.fixture(autouse=True)
def _no_retry_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http, "_sleep", lambda _: None)


@pytest.fixture
def make_client() -> Callable[[Handler], httpx.Client]:
    def factory(handler: Handler) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    return factory


@pytest.fixture
def database_url() -> str:
    """A PostgreSQL database the test may wipe; CI sets GRIDCAST_REQUIRE_DB=1."""
    if not TEST_DATABASE_URL:
        if os.environ.get("GRIDCAST_REQUIRE_DB"):
            pytest.fail("GRIDCAST_TEST_DATABASE_URL is not set")
        pytest.skip("GRIDCAST_TEST_DATABASE_URL is not set")
    return TEST_DATABASE_URL


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    """Empty database migrated to head."""
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    db.upgrade(database_url)
    yield engine
    engine.dispose()


NOW = datetime(2026, 12, 7, 19, 30, tzinfo=UTC)
