"""Database access for the API behind a narrow interface; tests use an in-memory one."""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol

import pandas as pd
from sqlalchemy import Connection, Engine, create_engine, select
from sqlalchemy.exc import InterfaceError, OperationalError

from gridcast.domain.contract import ForecastRun, QuantileForecast, check_forecast
from gridcast.errors import ContractViolationError, StoreUnavailableError
from gridcast.settings import Settings
from gridcast.storage import repository

FORECASTS = repository.FORECASTS

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StoredForecast:
    source: str
    model_version: str
    issued_at: datetime
    rows: tuple[QuantileForecast, ...]

    def complete(self, run: ForecastRun) -> bool:
        try:
            check_forecast(run, self.rows)
        except ContractViolationError:
            return False
        return True


class Store(Protocol):
    def stored_forecasts(self, day: date) -> list[StoredForecast]:
        """Every stored series for `day`, the latest issued first."""
        ...

    def load(self, start: datetime, end: datetime) -> pd.DataFrame:
        """grid_load values with start <= interval_start < end, indexed by interval_start."""
        ...

    def day_ahead_weather(self, start: datetime, end: datetime) -> pd.DataFrame:
        """day_ahead_weather rows with start <= valid_at < end (valid_at, variable, value,
        fetched_at)."""
        ...

    def save_forecast(
        self,
        *,
        source: str,
        model_version: str,
        target_day: date,
        issued_at: datetime,
        data_cutoff: datetime,
        rows: Sequence[QuantileForecast],
    ) -> None: ...

    def scores(self, start: date, end: date) -> pd.DataFrame:
        """forecast_scores rows with start <= target_day <= end."""
        ...

    def forecast_range(self, first: date, last: date) -> pd.DataFrame:
        """forecasts rows with first <= target_day <= last: target_day, source,
        model_version, issued_at, interval_start, p10, p50, p90."""
        ...

    def forecast_series(self, first: date, last: date) -> pd.DataFrame:
        """One row per stored series and day: target_day, source, model_version,
        intervals, issued_at (the newest)."""
        ...

    def first_forecast_day(self, source: str) -> date | None: ...

    def latest_measured(self) -> datetime | None: ...

    def runs(self, since: datetime) -> list[dict[str, Any]]:
        """pipeline_runs rows started at or after `since`, oldest first."""
        ...

    def unattended_since(self) -> datetime | None:
        """First scheduled run after the latest run not started by the schedule."""
        ...

    def decisions(self, limit: int) -> list[dict[str, Any]]:
        """decisions rows, latest first."""
        ...


def make_api_engine(settings: Settings) -> Engine:
    """Engine that fails fast when the database is down, so the fallbacks answer in time."""
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.api_db_timeout_seconds},
    )


class SqlStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def _connect(self) -> Iterator[Connection]:
        try:
            with self._engine.connect() as conn:
                yield conn
        except (OperationalError, InterfaceError) as exc:
            # The driver names the server and the user: for the log, never for clients.
            log.warning("database unavailable: %s", str(exc.orig or exc).strip())
            raise StoreUnavailableError("database unavailable") from exc

    def stored_forecasts(self, day: date) -> list[StoredForecast]:
        query = (
            select(
                FORECASTS.c.source,
                FORECASTS.c.model_version,
                FORECASTS.c.issued_at,
                FORECASTS.c.interval_start,
                FORECASTS.c.p10,
                FORECASTS.c.p50,
                FORECASTS.c.p90,
            )
            .where(FORECASTS.c.target_day == day)
            .order_by(FORECASTS.c.source, FORECASTS.c.model_version, FORECASTS.c.interval_start)
        )
        with self._connect() as conn:
            records = conn.execute(query).all()
        series: dict[tuple[str, str], list[tuple[datetime, QuantileForecast]]] = {}
        for source, version, issued_at, start, p10, p50, p90 in records:
            row = QuantileForecast(interval_start=start, p10=p10, p50=p50, p90=p90)
            series.setdefault((source, version), []).append((issued_at, row))
        found = [
            StoredForecast(
                source=source,
                model_version=version,
                issued_at=max(issued for issued, _ in rows),
                rows=tuple(row for _, row in rows),
            )
            for (source, version), rows in series.items()
        ]
        return sorted(found, key=lambda stored: stored.issued_at, reverse=True)

    def load(self, start: datetime, end: datetime) -> pd.DataFrame:
        with self._connect() as conn:
            return repository.read_load(conn, start, end)

    def day_ahead_weather(self, start: datetime, end: datetime) -> pd.DataFrame:
        with self._connect() as conn:
            return repository.read_day_ahead_weather(conn, start, end)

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
        with self._connect() as conn:
            repository.insert_forecast(
                conn,
                source=source,
                model_version=model_version,
                target_day=target_day,
                issued_at=issued_at,
                data_cutoff=data_cutoff,
                rows=rows,
            )
            conn.commit()

    def scores(self, start: date, end: date) -> pd.DataFrame:
        with self._connect() as conn:
            return repository.read_scores(conn, start, end)

    def forecast_range(self, first: date, last: date) -> pd.DataFrame:
        with self._connect() as conn:
            return repository.read_forecast_range(conn, first, last)

    def forecast_series(self, first: date, last: date) -> pd.DataFrame:
        with self._connect() as conn:
            return repository.read_forecast_series(conn, first, last)

    def first_forecast_day(self, source: str) -> date | None:
        with self._connect() as conn:
            return repository.first_forecast_day(conn, source)

    def latest_measured(self) -> datetime | None:
        with self._connect() as conn:
            return repository.latest_measured(conn)

    def runs(self, since: datetime) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return repository.read_runs(conn, since)

    def unattended_since(self) -> datetime | None:
        with self._connect() as conn:
            manual = repository.last_unattended_break(conn)
            return repository.first_scheduled_run(conn, manual)

    def decisions(self, limit: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return repository.read_decisions(conn, limit)
