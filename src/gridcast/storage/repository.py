"""Reads and idempotent writes. Every function takes an open connection."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

import pandas as pd
from sqlalchemy import Boolean, Connection, Table, and_, func, literal_column, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.sql.dml import ReturningInsert

from gridcast.data.frames import VALUE_COLUMNS
from gridcast.domain.contract import QuantileForecast
from gridcast.storage.models import (
    DayAheadWeather,
    Decision,
    Forecast,
    ForecastScore,
    GridLoad,
    PipelineRun,
    WeatherForecast,
)

LOAD = cast(Table, GridLoad.__table__)
FORECASTS = cast(Table, Forecast.__table__)
SCORES = cast(Table, ForecastScore.__table__)
WEATHER = cast(Table, WeatherForecast.__table__)
DAY_AHEAD = cast(Table, DayAheadWeather.__table__)
RUNS = cast(Table, PipelineRun.__table__)
DECISIONS = cast(Table, Decision.__table__)


@dataclass(frozen=True)
class UpsertCounts:
    inserted: int
    updated: int


def _none_if_nan(value: Any) -> Any:
    return None if pd.isna(value) else value


def upsert_load(conn: Connection, frame: pd.DataFrame, dataset: str) -> UpsertCounts:
    """Insert new intervals, update changed ones; never replace a value with null."""
    if frame.empty:
        return UpsertCounts(0, 0)
    rows = [
        {
            "interval_start": row["interval_start"].to_pydatetime(),
            "dataset": dataset,
            **{column: _none_if_nan(row[column]) for column in VALUE_COLUMNS},
        }
        for row in frame.to_dict("records")
    ]
    stmt = insert(LOAD)
    merged = {
        column: func.coalesce(stmt.excluded[column], LOAD.c[column]) for column in VALUE_COLUMNS
    }
    changed = [LOAD.c[column].is_distinct_from(merged[column]) for column in VALUE_COLUMNS]
    upsert: ReturningInsert[bool] = stmt.on_conflict_do_update(
        index_elements=[LOAD.c.interval_start],
        set_={**merged, "dataset": stmt.excluded.dataset, "updated_at": func.now()},
        where=or_(*changed),
    ).returning(literal_column("xmax = 0", Boolean).label("inserted"))
    inserted = updated = 0
    for start in range(0, len(rows), 5_000):
        for (was_inserted,) in conn.execute(upsert, rows[start : start + 5_000]):
            inserted += int(was_inserted)
            updated += int(not was_inserted)
    return UpsertCounts(inserted, updated)


def latest_measured(conn: Connection) -> datetime | None:
    value: datetime | None = conn.scalar(
        select(func.max(LOAD.c.interval_start)).where(LOAD.c.load_mw.is_not(None))
    )
    return value


def read_load(conn: Connection, start: datetime, end: datetime) -> pd.DataFrame:
    """Grid load rows with start <= interval_start < end, indexed by interval_start."""
    query = (
        select(LOAD.c.interval_start, *(LOAD.c[column] for column in VALUE_COLUMNS))
        .where(LOAD.c.interval_start >= start, LOAD.c.interval_start < end)
        .order_by(LOAD.c.interval_start)
    )
    frame = pd.DataFrame(conn.execute(query).all(), columns=["interval_start", *VALUE_COLUMNS])
    frame["interval_start"] = pd.to_datetime(frame["interval_start"], utc=True)
    return frame.set_index("interval_start").astype("float64")


def load_updated_at(conn: Connection, start: datetime, end: datetime) -> datetime | None:
    """Latest change to grid load rows with start <= interval_start < end."""
    value: datetime | None = conn.scalar(
        select(func.max(LOAD.c.updated_at)).where(
            LOAD.c.interval_start >= start, LOAD.c.interval_start < end
        )
    )
    return value


def forecast_exists(conn: Connection, source: str, model_version: str, day: date) -> bool:
    query = select(func.count()).where(
        FORECASTS.c.source == source,
        FORECASTS.c.model_version == model_version,
        FORECASTS.c.target_day == day,
    )
    return bool(conn.scalar(query))


def insert_forecast(
    conn: Connection,
    *,
    source: str,
    model_version: str,
    target_day: date,
    issued_at: datetime,
    data_cutoff: datetime,
    rows: Sequence[QuantileForecast],
) -> int:
    """Write a forecast once; intervals already stored are kept as first issued."""
    values = [
        {
            "source": source,
            "model_version": model_version,
            "target_day": target_day,
            "interval_start": row.interval_start,
            "p10": row.p10,
            "p50": row.p50,
            "p90": row.p90,
            "issued_at": issued_at,
            "data_cutoff": data_cutoff,
        }
        for row in rows
    ]
    stmt = insert(FORECASTS).on_conflict_do_nothing().returning(FORECASTS.c.id)
    return len(conn.execute(stmt, values).all()) if values else 0


def read_forecasts(conn: Connection, day: date) -> pd.DataFrame:
    query = (
        select(
            FORECASTS.c.source,
            FORECASTS.c.model_version,
            FORECASTS.c.interval_start,
            FORECASTS.c.p10,
            FORECASTS.c.p50,
            FORECASTS.c.p90,
        )
        .where(FORECASTS.c.target_day == day)
        .order_by(FORECASTS.c.source, FORECASTS.c.model_version, FORECASTS.c.interval_start)
    )
    columns = ["source", "model_version", "interval_start", "p10", "p50", "p90"]
    frame = pd.DataFrame(conn.execute(query).all(), columns=columns)
    frame["interval_start"] = pd.to_datetime(frame["interval_start"], utc=True)
    return frame


def unscored_days(conn: Connection, before: date) -> list[date]:
    """Days before `before` with a stored forecast that has no score yet."""
    scored = select(SCORES.c.target_day, SCORES.c.source, SCORES.c.model_version)
    key = tuple_(FORECASTS.c.target_day, FORECASTS.c.source, FORECASTS.c.model_version)
    query = (
        select(FORECASTS.c.target_day)
        .where(and_(FORECASTS.c.target_day < before, key.not_in(scored)))
        .distinct()
        .order_by(FORECASTS.c.target_day)
    )
    return list(conn.scalars(query))


def upsert_scores(conn: Connection, rows: Sequence[dict[str, Any]]) -> None:
    if not rows:
        return
    stmt = insert(SCORES)
    keys = ("intervals", "mae", "rmse", "pinball", "coverage", "load_updated_at")
    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[SCORES.c.target_day, SCORES.c.source, SCORES.c.model_version],
            set_={**{key: stmt.excluded[key] for key in keys}, "computed_at": func.now()},
        ),
        list(rows),
    )


def read_scores(conn: Connection, start: date, end: date) -> pd.DataFrame:
    """Scores with start <= target_day <= end."""
    columns = ["target_day", "source", "model_version", "intervals", "mae", "rmse"]
    columns += ["pinball", "coverage"]
    query = (
        select(*(SCORES.c[column] for column in columns))
        .where(SCORES.c.target_day >= start, SCORES.c.target_day <= end)
        .order_by(SCORES.c.target_day, SCORES.c.source, SCORES.c.model_version)
    )
    return pd.DataFrame(conn.execute(query).all(), columns=columns)


def weather_archived(conn: Connection, issued_on: date) -> bool:
    return bool(conn.scalar(select(func.count()).where(WEATHER.c.issued_on == issued_on)))


def insert_weather(conn: Connection, rows: Sequence[dict[str, Any]]) -> int:
    """Keep the first fetch of each issue day; later fetches the same day are ignored."""
    if not rows:
        return 0
    stmt = insert(WEATHER).on_conflict_do_nothing().returning(WEATHER.c.variable)
    return len(conn.execute(stmt, list(rows)).all())


def insert_day_ahead_weather(conn: Connection, hourly: pd.DataFrame, fetched_at: datetime) -> int:
    """Keep the first value of each hour and variable; a later fetch only fills a null."""
    rows = [
        {
            "valid_at": stamp.to_pydatetime(),
            "variable": variable,
            "value": _none_if_nan(value),
            "fetched_at": fetched_at,
        }
        for stamp, values in zip(
            pd.DatetimeIndex(hourly.index), hourly.to_dict("records"), strict=True
        )
        for variable, value in values.items()
    ]
    if not rows:
        return 0
    stmt = insert(DAY_AHEAD)
    upsert = stmt.on_conflict_do_update(
        index_elements=[DAY_AHEAD.c.valid_at, DAY_AHEAD.c.variable],
        set_={"value": stmt.excluded.value, "fetched_at": stmt.excluded.fetched_at},
        where=and_(DAY_AHEAD.c.value.is_(None), stmt.excluded.value.is_not(None)),
    ).returning(DAY_AHEAD.c.variable)
    return len(conn.execute(upsert, rows).all())


def read_day_ahead_weather(conn: Connection, start: datetime, end: datetime) -> pd.DataFrame:
    """Rows with `start <= valid_at < end`: valid_at, variable, value, fetched_at."""
    columns = ["valid_at", "variable", "value", "fetched_at"]
    query = (
        select(*(DAY_AHEAD.c[column] for column in columns))
        .where(DAY_AHEAD.c.valid_at >= start, DAY_AHEAD.c.valid_at < end)
        .order_by(DAY_AHEAD.c.valid_at, DAY_AHEAD.c.variable)
    )
    return pd.DataFrame(conn.execute(query).all(), columns=columns)


def record_run(conn: Connection, **values: Any) -> None:
    conn.execute(insert(RUNS).values(**values))


def last_run(conn: Connection, command: str) -> dict[str, Any] | None:
    query = (
        select(RUNS).where(RUNS.c.command == command).order_by(RUNS.c.started_at.desc()).limit(1)
    )
    row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def read_forecast_range(conn: Connection, first: date, last: date) -> pd.DataFrame:
    """Every stored forecast interval with first <= target_day <= last."""
    columns = ["target_day", "source", "model_version", "issued_at", "interval_start"]
    columns += ["p10", "p50", "p90"]
    query = (
        select(*(FORECASTS.c[column] for column in columns))
        .where(FORECASTS.c.target_day >= first, FORECASTS.c.target_day <= last)
        .order_by(FORECASTS.c.target_day, FORECASTS.c.source, FORECASTS.c.interval_start)
    )
    frame = pd.DataFrame(conn.execute(query).all(), columns=columns)
    frame["interval_start"] = pd.to_datetime(frame["interval_start"], utc=True)
    return frame


def read_forecast_series(conn: Connection, first: date, last: date) -> pd.DataFrame:
    """One row per stored series and day: target_day, source, model_version,
    intervals, issued_at (the newest)."""
    query = (
        select(
            FORECASTS.c.target_day,
            FORECASTS.c.source,
            FORECASTS.c.model_version,
            func.count().label("intervals"),
            func.max(FORECASTS.c.issued_at).label("issued_at"),
        )
        .where(FORECASTS.c.target_day >= first, FORECASTS.c.target_day <= last)
        .group_by(FORECASTS.c.target_day, FORECASTS.c.source, FORECASTS.c.model_version)
        .order_by(FORECASTS.c.target_day, FORECASTS.c.source, FORECASTS.c.model_version)
    )
    columns = ["target_day", "source", "model_version", "intervals", "issued_at"]
    return pd.DataFrame(conn.execute(query).all(), columns=columns)


def first_forecast_day(conn: Connection, source: str) -> date | None:
    value: date | None = conn.scalar(
        select(func.min(FORECASTS.c.target_day)).where(FORECASTS.c.source == source)
    )
    return value


def read_runs(conn: Connection, since: datetime) -> list[dict[str, Any]]:
    """pipeline_runs started at or after `since`, oldest first."""
    query = select(RUNS).where(RUNS.c.started_at >= since).order_by(RUNS.c.started_at, RUNS.c.id)
    return [dict(row) for row in conn.execute(query).mappings()]


def last_unattended_break(conn: Connection) -> datetime | None:
    """Start of the latest run not started by the schedule (manual or local)."""
    value: datetime | None = conn.scalar(
        select(func.max(RUNS.c.started_at)).where(RUNS.c.trigger != "schedule")
    )
    return value


def first_scheduled_run(conn: Connection, since: datetime | None) -> datetime | None:
    query = select(func.min(RUNS.c.started_at)).where(RUNS.c.trigger == "schedule")
    if since is not None:
        query = query.where(RUNS.c.started_at > since)
    value: datetime | None = conn.scalar(query)
    return value


def record_decision(conn: Connection, **values: Any) -> None:
    conn.execute(insert(DECISIONS).values(**values))


def latest_decision(conn: Connection, kind: str) -> dict[str, Any] | None:
    """The newest decision of one kind, or None."""
    query = (
        select(DECISIONS)
        .where(DECISIONS.c.kind == kind)
        .order_by(DECISIONS.c.decided_at.desc(), DECISIONS.c.id.desc())
        .limit(1)
    )
    row = conn.execute(query).mappings().first()
    return dict(row) if row is not None else None


def read_decisions(conn: Connection, limit: int) -> list[dict[str, Any]]:
    """Latest decisions first."""
    query = (
        select(DECISIONS)
        .order_by(DECISIONS.c.decided_at.desc(), DECISIONS.c.id.desc())
        .limit(limit)
    )
    return [dict(row) for row in conn.execute(query).mappings()]
