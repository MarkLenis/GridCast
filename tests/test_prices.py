"""Day-ahead prices: the Energy-Charts client and the Brussels day cut, on recorded answers."""

import itertools
from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx
import pytest

from gridcast.api.prices import PRICE_SOURCE, OneFetch, PricesNotPublishedError, day_prices
from gridcast.errors import SourceUnavailableError
from gridcast.sources.energy_charts import EnergyChartsClient, PricePoint, PriceSeries
from tests.conftest import Handler, energy_charts_body, json_response

MakeClient = Callable[[Handler], httpx.Client]
BASE = "https://energy-charts.test"
FETCHED = datetime(2026, 12, 13, 3, 40, tzinfo=UTC)


def client(make_client: MakeClient, handler: Handler) -> EnergyChartsClient:
    return EnergyChartsClient(make_client(handler), BASE + "/", clock=lambda: FETCHED)


def recorded(make_client: MakeClient, days: str) -> PriceSeries:
    first, last = (date.fromisoformat(d) for d in days.split("_"))
    body = energy_charts_body(days)
    return client(make_client, lambda _: json_response(body)).prices("BE", first, last)


def test_client_sends_zone_and_days(make_client: MakeClient) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return json_response(energy_charts_body("2026-12-12_2026-12-13"))

    series = client(make_client, handler).prices("BE", date(2026, 12, 12), date(2026, 12, 13))

    url = seen[0].url
    assert url.path == "/price"
    assert dict(url.params) == {"bzn": "BE", "start": "2026-12-12", "end": "2026-12-13"}
    assert series.zone == "BE"
    assert series.fetched_at == FETCHED
    assert len(series.points) == 192
    assert series.points[0] == PricePoint(datetime(2026, 12, 11, 23, tzinfo=UTC), 215.12)


def test_nothing_published_is_an_empty_series(make_client: MakeClient) -> None:
    answer = httpx.Response(404, content=b"no content available")
    series = client(make_client, lambda _: answer).prices(
        "BE", date(2026, 12, 14), date(2026, 12, 14)
    )
    assert series.points == ()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503),
        httpx.Response(200, content=b"not json"),
        json_response(["not", "an", "object"]),
        json_response({"unix_seconds": [1, 2], "price": [1.0]}),
        json_response({"unix_seconds": [1], "price": ["high"]}),
    ],
)
def test_bad_answers_are_named(make_client: MakeClient, response: httpx.Response) -> None:
    with pytest.raises(SourceUnavailableError):
        client(make_client, lambda _: response).prices("BE", date(2026, 12, 12), date(2026, 12, 13))


@pytest.mark.parametrize(
    ("days", "day", "steps", "first_step"),
    [
        ("2026-12-12_2026-12-13", date(2026, 12, 12), 96, datetime(2026, 12, 11, 23, tzinfo=UTC)),
        ("2026-12-12_2026-12-13", date(2026, 12, 13), 96, datetime(2026, 12, 12, 23, tzinfo=UTC)),
        ("2026-03-29_2026-03-30", date(2026, 3, 29), 92, datetime(2026, 3, 28, 23, tzinfo=UTC)),
        ("2025-10-25_2025-10-26", date(2025, 10, 26), 100, datetime(2025, 10, 25, 22, tzinfo=UTC)),
    ],
)
def test_day_prices_cut_the_brussels_day(
    make_client: MakeClient, days: str, day: date, steps: int, first_step: datetime
) -> None:
    out = day_prices(recorded(make_client, days), day)
    assert out.day == day
    assert (out.zone, out.unit, out.source) == ("BE", "EUR/MWh", PRICE_SOURCE)
    assert out.fetched_at == FETCHED
    assert len(out.timestamps) == len(out.price) == steps
    assert out.timestamps[0] == first_step
    assert all((b - a).total_seconds() == 900 for a, b in itertools.pairwise(out.timestamps))
    assert all(p is not None for p in out.price)


def test_tomorrow_not_published_yet(make_client: MakeClient) -> None:
    series = recorded(make_client, "2026-12-13_2026-12-14")
    assert len(day_prices(series, date(2026, 12, 13)).price) == 96
    with pytest.raises(PricesNotPublishedError, match="2026-12-14"):
        day_prices(series, date(2026, 12, 14))


def test_one_fetch_for_both_days() -> None:
    calls: list[tuple[date, date]] = []

    def failing(first: date, last: date) -> PriceSeries:
        calls.append((first, last))
        raise SourceUnavailableError("down")

    fetch = OneFetch(failing, date(2026, 12, 13), date(2026, 12, 14))
    for day in (date(2026, 12, 13), date(2026, 12, 14)):
        with pytest.raises(SourceUnavailableError, match="down"):
            fetch.day(day)
    assert calls == [(date(2026, 12, 13), date(2026, 12, 14))]
