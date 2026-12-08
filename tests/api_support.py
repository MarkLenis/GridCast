"""In-memory store and synthetic data for API tests."""

from collections.abc import Sequence
from datetime import date, datetime

import numpy as np
import pandas as pd

from gridcast.api.store import StoredForecast
from gridcast.data.frames import VALUE_COLUMNS
from gridcast.domain.contract import QuantileForecast, day_intervals, local_date
from gridcast.errors import StoreUnavailableError
from tests.synthetic import synthetic_history

HISTORY_COLUMNS = {
    "load": "load_mw",
    "elia_week_ahead": "week_ahead_p50",
    "elia_day_ahead": "day_ahead_p50",
    "elia_day_ahead_p10": "day_ahead_p10",
    "elia_day_ahead_p90": "day_ahead_p90",
}


def grid_load(first: date, days: int) -> pd.DataFrame:
    """grid_load-shaped frame: measured load and Elia forecasts, no most-recent series."""
    frame = synthetic_history(first, days).rename(columns=HISTORY_COLUMNS)
    return frame.reindex(columns=list(VALUE_COLUMNS)).astype("float64")


def flat_forecast(
    day: date, source: str, version: str, issued_at: datetime, p50: float = 10_000.0
) -> StoredForecast:
    rows = tuple(
        QuantileForecast(interval_start=t, p10=p50 - 100, p50=p50, p90=p50 + 100)
        for t in day_intervals(day)
    )
    return StoredForecast(source, version, issued_at, rows)


def as_forecast(day: date, values: pd.Series, source: str, issued_at: datetime) -> StoredForecast:
    rows = tuple(
        QuantileForecast(interval_start=t, p10=v, p50=v, p90=v)
        for t, v in values.reindex(pd.DatetimeIndex(day_intervals(day))).items()
    )
    return StoredForecast(source, "test", issued_at, rows)


class MemoryStore:
    def __init__(
        self,
        load: pd.DataFrame,
        forecasts: Sequence[StoredForecast] = (),
        scores: pd.DataFrame | None = None,
    ) -> None:
        self.load_frame = load
        self.weather_rows = pd.DataFrame(columns=["valid_at", "variable", "value", "fetched_at"])
        self.forecasts = list(forecasts)
        self.score_frame = scores if scores is not None else pd.DataFrame()
        self.saved: list[StoredForecast] = []
        self.down = False

    def _check(self) -> None:
        if self.down:
            raise StoreUnavailableError("connection refused")

    def stored_forecasts(self, day: date) -> list[StoredForecast]:
        self._check()
        found = [f for f in self.forecasts if local_date(f.rows[0].interval_start) == day]
        return sorted(found, key=lambda f: f.issued_at, reverse=True)

    def load(self, start: datetime, end: datetime) -> pd.DataFrame:
        self._check()
        index = pd.DatetimeIndex(self.load_frame.index)
        mask = np.asarray((index >= pd.Timestamp(start)) & (index < pd.Timestamp(end)))
        return self.load_frame[mask]

    def day_ahead_weather(self, start: datetime, end: datetime) -> pd.DataFrame:
        self._check()
        valid_at = pd.to_datetime(self.weather_rows["valid_at"], utc=True)
        mask = (valid_at >= pd.Timestamp(start)) & (valid_at < pd.Timestamp(end))
        return self.weather_rows[mask.to_numpy()]

    def save_forecast(
        self,
        *,
        source: str,
        model_version: str,
        target_day: date,
        issued_at: datetime,
        data_cutoff: datetime,
        rows: Sequence[QuantileForecast],
    ) -> None:
        self._check()
        stored = StoredForecast(source, model_version, issued_at, tuple(rows))
        self.saved.append(stored)
        self.forecasts.append(stored)

    def scores(self, start: date, end: date) -> pd.DataFrame:
        self._check()
        frame = self.score_frame
        if frame.empty:
            return frame
        return frame[(frame["target_day"] >= start) & (frame["target_day"] <= end)]
