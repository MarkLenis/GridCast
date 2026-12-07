"""Live checks that the data sources support the forecast contract."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from gridcast.domain.contract import INTERVAL, ForecastRun
from gridcast.errors import SourceUnavailableError
from gridcast.settings import Settings
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def run_probe(
    settings: Settings, elia: EliaClient, weather: OpenMeteoClient, now: datetime
) -> list[Check]:
    run = ForecastRun.issued_on(now)
    checks: dict[str, Callable[[], Check]] = {
        "elia_history_complete": lambda: _history_complete(settings, elia, run),
        "elia_week_ahead_ready": lambda: _week_ahead_ready(settings, elia, run),
        "open_meteo_forecast_ready": lambda: _weather_forecast_ready(settings, weather, run),
        "open_meteo_day_ahead_archive": lambda: _weather_archive(settings, weather, run),
    }
    results = []
    for name, check in checks.items():
        try:
            results.append(check())
        except SourceUnavailableError as exc:
            results.append(Check(name, ok=False, detail=str(exc)))
    return results


def _history_complete(settings: Settings, elia: EliaClient, run: ForecastRun) -> Check:
    latest = elia.latest(settings.elia_history_dataset, "totalload")
    ok = latest is not None and latest + INTERVAL >= run.data_cutoff
    return Check(
        "elia_history_complete",
        ok,
        f"latest measured interval {latest}, data cutoff {run.data_cutoff}",
    )


def _week_ahead_ready(settings: Settings, elia: EliaClient, run: ForecastRun) -> Check:
    start, end = run.intervals[0], run.intervals[-1] + INTERVAL
    rows = elia.records(
        settings.elia_recent_dataset,
        where=(
            f"datetime >= '{start.isoformat()}' and datetime < '{end.isoformat()}'"
            " and weekaheadforecast is not null"
        ),
        select="datetime",
        limit=100,
    )
    expected = len(run.intervals)
    return Check(
        "elia_week_ahead_ready",
        len(rows) == expected,
        f"{len(rows)}/{expected} week-ahead intervals for {run.target_day}",
    )


def _weather_forecast_ready(
    settings: Settings, weather: OpenMeteoClient, run: ForecastRun
) -> Check:
    start, end = run.intervals[0], run.intervals[-1]
    series = weather.hourly(
        str(settings.open_meteo_forecast_url), ["temperature_2m"], start.date(), end.date()
    )
    hours = {t.replace(minute=0) for t in run.intervals}
    values = dict(zip(series["time"], series["temperature_2m"], strict=True))
    present = sum(values.get(h.strftime("%Y-%m-%dT%H:%M")) is not None for h in hours)
    return Check(
        "open_meteo_forecast_ready",
        present == len(hours),
        f"{present}/{len(hours)} hourly temperatures for {run.target_day}",
    )


def _weather_archive(settings: Settings, weather: OpenMeteoClient, run: ForecastRun) -> Check:
    day = run.target_day - timedelta(days=365)
    series = weather.hourly(
        str(settings.open_meteo_previous_runs_url),
        ["temperature_2m_previous_day1"],
        day,
        day,
    )
    present = sum(v is not None for v in series["temperature_2m_previous_day1"])
    return Check(
        "open_meteo_day_ahead_archive",
        present == 24,
        f"{present}/24 archived day-ahead temperatures for {day}",
    )
