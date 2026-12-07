"""Forecast contract.

A forecast is issued daily at 09:00 Europe/Brussels for every 15-minute interval
of the next local day. Only observations before the start of the issue day
(local midnight) may be used, whenever the run actually starts. Local days have
96 intervals, 92 on the spring DST switch and 100 on the autumn one. All
timestamps are stored and exchanged in UTC.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Self
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator

from gridcast.errors import ContractViolationError

TIMEZONE = ZoneInfo("Europe/Brussels")
ISSUE_TIME = time(9, 0)
INTERVAL = timedelta(minutes=15)
QUANTILES = (0.1, 0.5, 0.9)


def local_day_bounds(day: date) -> tuple[datetime, datetime]:
    """UTC start (inclusive) and end (exclusive) of a Belgian local day."""
    start = datetime.combine(day, time.min, TIMEZONE)
    end = datetime.combine(day + timedelta(days=1), time.min, TIMEZONE)
    return start.astimezone(UTC), end.astimezone(UTC)


def day_intervals(day: date) -> tuple[datetime, ...]:
    """UTC start times of all 15-minute intervals of a Belgian local day."""
    start, end = local_day_bounds(day)
    count = (end - start) // INTERVAL
    return tuple(start + i * INTERVAL for i in range(count))


def local_date(moment: datetime) -> date:
    if moment.tzinfo is None:
        raise ValueError("naive datetime")
    return moment.astimezone(TIMEZONE).date()


@dataclass(frozen=True)
class ForecastRun:
    """When a forecast for one target day is issued and which data it may use."""

    target_day: date

    @classmethod
    def issued_on(cls, moment: datetime) -> Self:
        """Run whose target is the local day after `moment`."""
        return cls(local_date(moment) + timedelta(days=1))

    @property
    def issue_day(self) -> date:
        return self.target_day - timedelta(days=1)

    @property
    def issued_at(self) -> datetime:
        """Nominal issue time in UTC."""
        return datetime.combine(self.issue_day, ISSUE_TIME, TIMEZONE).astimezone(UTC)

    @property
    def data_cutoff(self) -> datetime:
        """Observations must start strictly before this UTC instant."""
        return local_day_bounds(self.issue_day)[0]

    @property
    def intervals(self) -> tuple[datetime, ...]:
        return day_intervals(self.target_day)

    def may_use(self, observed_at: datetime) -> bool:
        return observed_at < self.data_cutoff


class QuantileForecast(BaseModel):
    """One interval of a forecast, in MW."""

    model_config = ConfigDict(frozen=True)

    interval_start: AwareDatetime
    p10: float
    p50: float
    p90: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.p10 <= self.p50 <= self.p90:
            raise ValueError("quantiles must satisfy p10 <= p50 <= p90")
        return self


def check_forecast(run: ForecastRun, rows: Iterable[QuantileForecast]) -> None:
    """Raise ContractViolationError unless rows cover the target day exactly once."""
    starts = [row.interval_start.astimezone(UTC) for row in rows]
    if len(starts) != len(set(starts)):
        raise ContractViolationError("duplicate intervals")
    expected = set(run.intervals)
    if missing := expected.difference(starts):
        raise ContractViolationError(f"{len(missing)} intervals missing for {run.target_day}")
    if extra := set(starts).difference(expected):
        raise ContractViolationError(f"{len(extra)} intervals outside {run.target_day}")
