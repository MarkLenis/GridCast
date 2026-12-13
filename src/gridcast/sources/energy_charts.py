"""Energy-Charts (Fraunhofer ISE) day-ahead prices per bidding zone.

GET /price?bzn=BE&start=YYYY-MM-DD&end=YYYY-MM-DD gives `unix_seconds` and `price`
(EUR/MWh) from local midnight of `start` through the whole `end` day, at the market's
step: 15 minutes since 2025-10-01. A range with nothing published answers 404.
Data CC BY 4.0, Bundesnetzagentur | SMARD.de; about 2 requests a minute are allowed.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx

from gridcast.errors import SourceUnavailableError
from gridcast.sources.http import get_json


@dataclass(frozen=True)
class PricePoint:
    start: datetime  # UTC start of the step
    price: float | None  # EUR/MWh


@dataclass(frozen=True)
class PriceSeries:
    zone: str
    fetched_at: datetime
    points: tuple[PricePoint, ...]  # oldest first


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


class EnergyChartsClient:
    def __init__(
        self,
        client: httpx.Client,
        base_url: str,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._clock = clock

    def prices(self, zone: str, start: date, end: date) -> PriceSeries:
        """Day-ahead prices from `start` through `end`; empty when none are published."""
        params = {"bzn": zone, "start": start.isoformat(), "end": end.isoformat()}
        body = get_json(
            self._client, f"{self._base_url}/price", params, empty_statuses=frozenset({404})
        )
        fetched_at = self._clock()
        if body is None:
            return PriceSeries(zone, fetched_at, ())
        return PriceSeries(zone, fetched_at, _points(body))


def _points(body: Any) -> tuple[PricePoint, ...]:
    if not isinstance(body, dict):
        raise SourceUnavailableError("unexpected Energy-Charts response")
    stamps, prices = body.get("unix_seconds"), body.get("price")
    if not isinstance(stamps, list) or not isinstance(prices, list) or len(stamps) != len(prices):
        raise SourceUnavailableError("unexpected Energy-Charts price response")
    try:
        points = [
            PricePoint(datetime.fromtimestamp(int(s), UTC), None if p is None else float(p))
            for s, p in zip(stamps, prices, strict=True)
        ]
    except (TypeError, ValueError) as exc:
        raise SourceUnavailableError(f"unexpected Energy-Charts price value: {exc}") from exc
    return tuple(sorted(points, key=lambda point: point.start))
