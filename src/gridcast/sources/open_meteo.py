"""Open-Meteo forecast and previous-runs APIs (hourly series, UTC)."""

from datetime import date
from typing import Any

import httpx

from gridcast.errors import SourceUnavailableError
from gridcast.sources.http import get_json

Series = dict[str, list[Any]]


class OpenMeteoClient:
    def __init__(self, client: httpx.Client, latitude: float, longitude: float) -> None:
        self._client = client
        self._location = {"latitude": latitude, "longitude": longitude}

    def hourly(self, url: str, variables: list[str], start: date, end: date) -> Series:
        params = {
            **self._location,
            "hourly": ",".join(variables),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "timezone": "UTC",
        }
        body = get_json(self._client, url, params)
        hourly = body.get("hourly") if isinstance(body, dict) else None
        if not isinstance(hourly, dict) or "time" not in hourly:
            raise SourceUnavailableError(f"unexpected Open-Meteo response from {url}")
        return hourly
