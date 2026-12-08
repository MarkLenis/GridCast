"""Fallback chain: the API answers with the best forecast it can get and says how.

1. our model, stored by the daily cycle;
2. our model, computed now from the database once the run's data cutoff has passed,
   and stored when the day has not started yet;
3. an earlier model version stored for the day;
4. Elia's own forecast for the day (day-ahead, most recent, week-ahead);
5. the naive baseline, stored or computed (same interval one, else two weeks earlier);
6. the last forecast served for the day, kept in memory, when the database is down.

Steps 3-6 are marked degraded. With nothing left, ForecastUnavailableError (HTTP 503).
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

import pandas as pd

from gridcast.api.serving_model import ServingModel
from gridcast.api.store import Store, StoredForecast
from gridcast.data.baseline import NAIVE_SOURCE, NAIVE_VERSION, naive_forecast
from gridcast.data.evaluation import ELIA_SOURCE
from gridcast.domain.contract import (
    ForecastRun,
    QuantileForecast,
    check_forecast,
    local_date,
    local_day_bounds,
)
from gridcast.domain.features import WEEKDAY_LAGS
from gridcast.domain.weather import known_at, per_interval
from gridcast.errors import (
    ContractViolationError,
    GridcastError,
    InsufficientDataError,
    StoreUnavailableError,
)
from gridcast.modeling.training import forecast_day
from gridcast.settings import Settings

log = logging.getLogger(__name__)

MODEL_SOURCE = "model"
WEATHER_MARGIN = timedelta(hours=1)  # hours either side of the load window, for interpolation
# Elia series in order of preference: (model_version, P10, P50, P90 columns of grid_load).
# Week-ahead has no band, so its interval collapses to P50.
ELIA_SERIES = (
    ("day_ahead", "day_ahead_p10", "day_ahead_p50", "day_ahead_p90"),
    ("most_recent", "most_recent_p10", "most_recent_p50", "most_recent_p90"),
    ("week_ahead", "week_ahead_p50", "week_ahead_p50", "week_ahead_p50"),
)


class Method(StrEnum):
    STORED = "stored"
    COMPUTED = "computed"
    CACHED = "cached"


class ForecastUnavailableError(GridcastError):
    """No step of the chain produced a forecast for the day."""


@dataclass(frozen=True)
class ServedForecast:
    target_day: date
    source: str
    model_version: str
    method: Method
    degraded: bool
    issued_at: datetime | None
    rows: tuple[QuantileForecast, ...]


def utc_now() -> datetime:
    return datetime.now(UTC)


def elia_forecast(run: ForecastRun, load: pd.DataFrame) -> tuple[str, list[QuantileForecast]]:
    """Elia's preferred complete series for the day, as quantiles."""
    day = load.reindex(pd.DatetimeIndex(run.intervals))
    for version, *columns in ELIA_SERIES:
        values = day[columns]
        if values.isna().any().any():
            continue
        rows = [
            QuantileForecast(interval_start=start, p10=min(p10, p50), p50=p50, p90=max(p90, p50))
            for start, (p10, p50, p90) in zip(
                run.intervals, values.itertuples(index=False), strict=True
            )
        ]
        return version, rows
    raise InsufficientDataError(f"no complete Elia forecast for {run.target_day}")


class ForecastService:
    def __init__(
        self,
        store: Store,
        model: ServingModel | None,
        settings: Settings,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store = store
        self.model = model
        self._settings = settings
        self._clock = clock
        self._cache: dict[date, ServedForecast] = {}
        self._lock = threading.Lock()

    def now(self) -> datetime:
        return self._clock()

    def today(self) -> date:
        return local_date(self._clock())

    def forecast(self, day: date) -> ServedForecast:
        try:
            served = self._chain(ForecastRun(day))
        except StoreUnavailableError as exc:
            log.warning("database unavailable for %s: %s", day, exc)
        else:
            self._remember(served)
            return served
        with self._lock:
            cached = self._cache.get(day)
        if cached is None:
            raise ForecastUnavailableError(f"no forecast for {day}: database unavailable")
        return replace(cached, method=Method.CACHED, degraded=True)

    def _remember(self, served: ServedForecast) -> None:
        oldest = self.today() - timedelta(days=self._settings.api_cache_days)
        with self._lock:
            self._cache[served.target_day] = served
            for day in [d for d in self._cache if d < oldest]:
                del self._cache[day]

    def _chain(self, run: ForecastRun) -> ServedForecast:
        stored = [s for s in self.store.stored_forecasts(run.target_day) if s.complete(run)]
        models = [s for s in stored if s.source == MODEL_SOURCE]
        if self.model is not None:
            own = [s for s in models if s.model_version == self.model.version]
            if own:
                return self._served(run, own[0], degraded=False)
        load = self._history(run)
        # Before the run's data cutoff the model would see less data than the contract
        # promises, so a forecast two or more days ahead is never computed.
        if self.model is not None and self._clock() >= run.data_cutoff:
            try:
                return self._compute(run, self.model, load)
            except (InsufficientDataError, ContractViolationError) as exc:
                log.warning("model cannot forecast %s: %s", run.target_day, exc)
        if models:
            return self._served(run, models[0], degraded=True)
        try:
            version, rows = elia_forecast(run, load)
            return self._fallback(run, ELIA_SOURCE, version, Method.STORED, rows)
        except InsufficientDataError as exc:
            log.warning("%s", exc)
        naive = [s for s in stored if s.source == NAIVE_SOURCE]
        if naive:
            return self._served(run, naive[0], degraded=True)
        try:
            rows = naive_forecast(run, load["load_mw"], self._settings.naive_band_days)
            check_forecast(run, rows)
        except (InsufficientDataError, ContractViolationError) as exc:
            raise ForecastUnavailableError(f"no forecast for {run.target_day}: {exc}") from exc
        return self._fallback(run, NAIVE_SOURCE, NAIVE_VERSION, Method.COMPUTED, rows)

    def _window_start(self, run: ForecastRun) -> datetime:
        """Start of the oldest lag day any step needs."""
        days = max(max(WEEKDAY_LAGS), self._settings.naive_band_days + 14) + 2
        return local_day_bounds(run.target_day - timedelta(days=days))[0]

    def _history(self, run: ForecastRun) -> pd.DataFrame:
        """Load and Elia forecasts from the oldest lag any step needs to the end of the day."""
        return self.store.load(self._window_start(run), local_day_bounds(run.target_day)[1])

    def _weather(self, run: ForecastRun) -> pd.DataFrame:
        """Day-ahead weather per interval over the load window, as known at the issue time."""
        start = self._window_start(run) - WEATHER_MARGIN
        end = local_day_bounds(run.target_day)[1] + WEATHER_MARGIN
        rows = self.store.day_ahead_weather(start, end)
        return per_interval(known_at(rows, run.issued_at))

    def _compute(self, run: ForecastRun, model: ServingModel, load: pd.DataFrame) -> ServedForecast:
        weather = self._weather(run) if model.model.uses_weather else None
        rows = forecast_day(model.model, load["load_mw"], run.target_day, weather)
        issued_at = self._clock()
        # Only a forecast made before its day starts is stored, so scores stay honest.
        if issued_at < run.intervals[0]:
            self.store.save_forecast(
                source=MODEL_SOURCE,
                model_version=model.version,
                target_day=run.target_day,
                issued_at=issued_at,
                data_cutoff=run.data_cutoff,
                rows=rows,
            )
        return ServedForecast(
            target_day=run.target_day,
            source=MODEL_SOURCE,
            model_version=model.version,
            method=Method.COMPUTED,
            degraded=False,
            issued_at=issued_at,
            rows=tuple(rows),
        )

    @staticmethod
    def _served(run: ForecastRun, stored: StoredForecast, *, degraded: bool) -> ServedForecast:
        return ServedForecast(
            target_day=run.target_day,
            source=stored.source,
            model_version=stored.model_version,
            method=Method.STORED,
            degraded=degraded,
            issued_at=stored.issued_at,
            rows=stored.rows,
        )

    @staticmethod
    def _fallback(
        run: ForecastRun, source: str, version: str, method: Method, rows: list[QuantileForecast]
    ) -> ServedForecast:
        """A degraded forecast read or derived now, without an issue time of ours."""
        return ServedForecast(
            target_day=run.target_day,
            source=source,
            model_version=version,
            method=method,
            degraded=True,
            issued_at=None,
            rows=tuple(rows),
        )
