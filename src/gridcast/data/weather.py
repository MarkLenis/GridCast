"""Daily archive of Open-Meteo forecasts, so model v2 can train on what was known."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection

from gridcast.domain.contract import local_date
from gridcast.errors import SourceUnavailableError
from gridcast.settings import Settings
from gridcast.sources.open_meteo import OpenMeteoClient, Series
from gridcast.storage import repository
from gridcast.storage.rawstore import RawStore, raw_key


@dataclass(frozen=True)
class WeatherResult:
    issued_on: str
    rows: int
    raw_uri: str | None
    skipped: bool


def weather_rows(
    series: Series, variables: tuple[str, ...], fetched_at: datetime
) -> list[dict[str, object]]:
    times = series["time"]
    for variable in variables:
        if len(series.get(variable, [])) != len(times):
            raise SourceUnavailableError(f"Open-Meteo returned no full series for {variable}")
    issued_on = local_date(fetched_at)
    return [
        {
            "issued_on": issued_on,
            "valid_at": datetime.fromisoformat(stamp).replace(tzinfo=UTC),
            "variable": variable,
            "value": None if value is None else float(value),
            "fetched_at": fetched_at,
        }
        for variable in variables
        for stamp, value in zip(times, series[variable], strict=True)
    ]


def archive_weather(
    settings: Settings,
    conn: Connection,
    weather: OpenMeteoClient,
    store: RawStore,
    now: datetime,
) -> WeatherResult:
    """Fetch today's forecast for the next days once per local day and keep it."""
    issued_on = local_date(now)
    if repository.weather_archived(conn, issued_on):
        return WeatherResult(issued_on.isoformat(), 0, None, skipped=True)
    variables = settings.weather_variables
    end = issued_on + timedelta(days=settings.weather_forecast_days - 1)
    series = weather.hourly(str(settings.open_meteo_forecast_url), list(variables), issued_on, end)
    payload = {
        "latitude": settings.weather_latitude,
        "longitude": settings.weather_longitude,
        "fetched_at": now.isoformat(),
        "hourly": series,
    }
    raw_uri = store.put(raw_key("open-meteo/forecast", now), json.dumps(payload).encode())
    rows = repository.insert_weather(conn, weather_rows(series, variables, now))
    conn.commit()
    return WeatherResult(issued_on.isoformat(), rows, raw_uri, skipped=False)
