"""Database schema. Change it only through an Alembic migration."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Identity,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

UtcDateTime = DateTime(timezone=True)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class GridLoad(Base):
    """Elia measured load and Elia's own forecasts per 15-minute interval (MW)."""

    __tablename__ = "grid_load"

    interval_start: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True)
    load_mw: Mapped[float | None] = mapped_column(Float)
    day_ahead_p10: Mapped[float | None] = mapped_column(Float)
    day_ahead_p50: Mapped[float | None] = mapped_column(Float)
    day_ahead_p90: Mapped[float | None] = mapped_column(Float)
    week_ahead_p50: Mapped[float | None] = mapped_column(Float)
    most_recent_p10: Mapped[float | None] = mapped_column(Float)
    most_recent_p50: Mapped[float | None] = mapped_column(Float)
    most_recent_p90: Mapped[float | None] = mapped_column(Float)
    dataset: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())


class Forecast(Base):
    """Our forecasts (naive baseline, models), one row per interval, written once."""

    __tablename__ = "forecasts"
    __table_args__ = (
        UniqueConstraint("source", "model_version", "interval_start"),
        CheckConstraint("p10 <= p50 AND p50 <= p90", name="ordered_quantiles"),
        Index(None, "target_day", "source", "model_version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    model_version: Mapped[str] = mapped_column(String(64))
    target_day: Mapped[date] = mapped_column(Date)
    interval_start: Mapped[datetime] = mapped_column(UtcDateTime)
    p10: Mapped[float] = mapped_column(Float)
    p50: Mapped[float] = mapped_column(Float)
    p90: Mapped[float] = mapped_column(Float)
    issued_at: Mapped[datetime] = mapped_column(UtcDateTime)
    data_cutoff: Mapped[datetime] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())


class ForecastScore(Base):
    """Error of one forecast series on one local day, computed once actuals are complete.

    Computed once and never revised: `load_updated_at` records which state of the
    measured load it used (latest `grid_load.updated_at` of the day).
    """

    __tablename__ = "forecast_scores"
    __table_args__ = (UniqueConstraint("target_day", "source", "model_version"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    target_day: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(32))
    model_version: Mapped[str] = mapped_column(String(64))
    intervals: Mapped[int] = mapped_column(Integer)
    mae: Mapped[float] = mapped_column(Float)
    rmse: Mapped[float] = mapped_column(Float)
    pinball: Mapped[float | None] = mapped_column(Float)
    coverage: Mapped[float | None] = mapped_column(Float)
    load_updated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    computed_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())


class WeatherForecast(Base):
    """Open-Meteo forecasts as fetched on `issued_on`, kept for honest weather features."""

    __tablename__ = "weather_forecasts"

    issued_on: Mapped[date] = mapped_column(Date, primary_key=True)
    valid_at: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True)
    variable: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime)


class DayAheadWeather(Base):
    """National day-ahead weather per hour (`domain.weather` names), first fetch kept.

    Filled by the daily `weather` step; a value fetched after its day's issue time
    is not used for that day.
    """

    __tablename__ = "day_ahead_weather"

    valid_at: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True)
    variable: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime)


class PipelineRun(Base):
    """One execution of a pipeline command: what ran, how it was triggered, how it ended."""

    __tablename__ = "pipeline_runs"
    __table_args__ = (Index(None, "command", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    command: Mapped[str] = mapped_column(String(32))
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime] = mapped_column(UtcDateTime)
    target_day: Mapped[date | None] = mapped_column(Date)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    run_url: Mapped[str | None] = mapped_column(Text)


class Decision(Base):
    """A model lifecycle decision: gate verdict, registration, promotion or rollback."""

    __tablename__ = "decisions"
    __table_args__ = (Index(None, "decided_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    decided_at: Mapped[datetime] = mapped_column(UtcDateTime)
    kind: Mapped[str] = mapped_column(String(32))
    model_version: Mapped[str | None] = mapped_column(String(64))
    features: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    run_url: Mapped[str | None] = mapped_column(Text)
