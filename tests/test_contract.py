from datetime import UTC, date, datetime
from itertools import pairwise

import pytest
from pydantic import ValidationError

from gridcast.domain.contract import (
    INTERVAL,
    ForecastRun,
    QuantileForecast,
    check_forecast,
    day_intervals,
    local_date,
    local_day_bounds,
)
from gridcast.errors import ContractViolationError

WINTER = date(2026, 12, 8)
SPRING_DST = date(2026, 3, 29)
AUTUMN_DST = date(2026, 10, 25)


@pytest.mark.parametrize(
    ("day", "count"),
    [(WINTER, 96), (date(2026, 7, 1), 96), (SPRING_DST, 92), (AUTUMN_DST, 100)],
)
def test_day_interval_count(day: date, count: int) -> None:
    assert len(day_intervals(day)) == count


@pytest.mark.parametrize("day", [WINTER, SPRING_DST, AUTUMN_DST])
def test_intervals_are_contiguous_utc_and_cover_the_day(day: date) -> None:
    intervals = day_intervals(day)
    start, end = local_day_bounds(day)
    assert intervals[0] == start
    assert intervals[-1] + INTERVAL == end
    assert all(b - a == INTERVAL for a, b in pairwise(intervals))
    assert all(t.tzinfo == UTC for t in intervals)


def test_winter_day_starts_at_23_utc() -> None:
    assert local_day_bounds(WINTER) == (
        datetime(2026, 12, 7, 23, tzinfo=UTC),
        datetime(2026, 12, 8, 23, tzinfo=UTC),
    )


def test_run_timing_in_winter() -> None:
    run = ForecastRun(WINTER)
    assert run.issue_day == date(2026, 12, 7)
    assert run.issued_at == datetime(2026, 12, 7, 8, tzinfo=UTC)
    assert run.data_cutoff == datetime(2026, 12, 6, 23, tzinfo=UTC)


def test_run_timing_in_summer() -> None:
    run = ForecastRun(date(2026, 7, 2))
    assert run.issued_at == datetime(2026, 7, 1, 7, tzinfo=UTC)
    assert run.data_cutoff == datetime(2026, 6, 30, 22, tzinfo=UTC)


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 12, 6, 23, 0, tzinfo=UTC),  # local midnight
        datetime(2026, 12, 7, 8, 7, tzinfo=UTC),  # late scheduled run
        datetime(2026, 12, 7, 22, 59, tzinfo=UTC),  # last local minute
    ],
)
def test_issued_on_targets_next_local_day(moment: datetime) -> None:
    assert ForecastRun.issued_on(moment).target_day == WINTER


def test_cutoff_excludes_issue_day() -> None:
    run = ForecastRun(WINTER)
    assert run.may_use(run.data_cutoff - INTERVAL)
    assert not run.may_use(run.data_cutoff)
    assert not run.may_use(run.issued_at)


def test_local_date_rejects_naive() -> None:
    with pytest.raises(ValueError, match="naive"):
        local_date(datetime(2026, 1, 1))  # noqa: DTZ001


def _forecast(day: date) -> list[QuantileForecast]:
    return [
        QuantileForecast(interval_start=t, p10=9.0, p50=10.0, p90=11.0) for t in day_intervals(day)
    ]


def test_quantiles_must_be_ordered() -> None:
    with pytest.raises(ValidationError, match="p10 <= p50 <= p90"):
        QuantileForecast(interval_start=datetime(2026, 1, 1, tzinfo=UTC), p10=10, p50=9, p90=11)


def test_quantile_forecast_requires_aware_datetime() -> None:
    with pytest.raises(ValidationError):
        QuantileForecast(interval_start=datetime(2026, 1, 1), p10=1, p50=2, p90=3)  # noqa: DTZ001


@pytest.mark.parametrize("day", [WINTER, SPRING_DST, AUTUMN_DST])
def test_complete_forecast_passes(day: date) -> None:
    check_forecast(ForecastRun(day), _forecast(day))


def test_forecast_with_local_offsets_passes() -> None:
    rows = [
        r.model_copy(update={"interval_start": r.interval_start.astimezone()})
        for r in _forecast(WINTER)
    ]
    check_forecast(ForecastRun(WINTER), rows)


def test_missing_interval_fails() -> None:
    with pytest.raises(ContractViolationError, match="1 intervals missing"):
        check_forecast(ForecastRun(WINTER), _forecast(WINTER)[:-1])


def test_duplicate_interval_fails() -> None:
    rows = _forecast(WINTER)
    with pytest.raises(ContractViolationError, match="duplicate"):
        check_forecast(ForecastRun(WINTER), [*rows, rows[0]])


def test_interval_outside_day_fails() -> None:
    rows = _forecast(WINTER)
    stray = rows[0].model_copy(update={"interval_start": rows[-1].interval_start + INTERVAL})
    with pytest.raises(ContractViolationError, match="1 intervals outside"):
        check_forecast(ForecastRun(WINTER), [*rows, stray])
