"""Day-ahead electricity prices for the site, from Energy-Charts.

Only `gridcast site-export` answers these; the live API has no price routes, so the
site reads them from the snapshot in both modes.
"""

from collections.abc import Callable
from datetime import date

from gridcast.api.schemas import PricesOut
from gridcast.domain.contract import local_date
from gridcast.errors import GridcastError
from gridcast.sources.energy_charts import PriceSeries

PRICE_SOURCE = "Energy-Charts, Bundesnetzagentur | SMARD.de"
PRICE_UNIT = "EUR/MWh"

PriceFetch = Callable[[date, date], PriceSeries]  # prices from the first day through the last


class PricesNotPublishedError(GridcastError):
    """The source holds no price for the day yet (tomorrow's come early afternoon, Brussels)."""


def day_prices(series: PriceSeries, day: date) -> PricesOut:
    """The Brussels local day's prices out of a longer series, at the source's step."""
    points = [point for point in series.points if local_date(point.start) == day]
    if not any(point.price is not None for point in points):
        raise PricesNotPublishedError(f"day-ahead prices for {day} are not published yet")
    return PricesOut(
        day=day,
        zone=series.zone,
        unit=PRICE_UNIT,
        source=PRICE_SOURCE,
        fetched_at=series.fetched_at,
        timestamps=[point.start for point in points],
        price=[point.price for point in points],
    )


class OneFetch:
    """Fetch once and remember the answer or the failure: one request for both days."""

    def __init__(self, fetch: PriceFetch, first: date, last: date) -> None:
        self._fetch = fetch
        self._days = (first, last)
        self._result: PriceSeries | GridcastError | None = None

    def __call__(self) -> PriceSeries:
        if self._result is None:
            try:
                self._result = self._fetch(*self._days)
            except GridcastError as exc:
                self._result = exc
        if isinstance(self._result, GridcastError):
            raise self._result
        return self._result

    def day(self, day: date) -> PricesOut:
        return day_prices(self(), day)
