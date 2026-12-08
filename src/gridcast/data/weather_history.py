"""Weather history for training: day-ahead forecasts, with reanalysis for the years before.

The model needs, for every hour, the forecast known at the issue time of the hour's
local day (09:00 the day before). Open-Meteo's previous-runs archive gives
`<variable>_previous_day2`, the value forecast about 48 hours before the hour, by runs
that were out before that issue time for every hour of the day; `_previous_day1`
(about 24 hours before) is not out yet at 09:00 for most of the next day, so it
would leak. That archive is complete from late January 2024 (`DAY_AHEAD_FROM`).

Older hours come from the ERA5 reanalysis (actual weather), so the model learns how
load answers to weather over all its training years. Only training rows before
`DAY_AHEAD_FROM` see it: every backtest and served day uses day-ahead forecasts.

Responses are cached per source, point and year, so a rate-limited run can be resumed.
"""

import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from gridcast.domain.weather import POINTS, VARIABLES, national, per_interval
from gridcast.errors import SourceUnavailableError
from gridcast.sources.open_meteo import OpenMeteoClient, Series

LEAD_SUFFIX = "_previous_day2"
DAY_AHEAD_FROM = date(2024, 2, 1)  # first whole month of the previous-runs archive
REANALYSIS_FROM = date(2014, 12, 1)  # a month before the Elia history, for the lags
STABLE_AFTER_DAYS = 7  # a cached year whose end is older than this is not fetched again
PAUSE_SECONDS = 1.0  # between requests, under Open-Meteo's per-minute limit
RETRY_PAUSES = (60.0, 120.0, 300.0)  # after a rate-limited or failed request
DAY_AHEAD, REANALYSIS = "day-ahead", "reanalysis"


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _years(start: date, end: date) -> list[tuple[date, date]]:
    spans = []
    while start <= end:
        last = min(end, date(start.year, 12, 31))
        spans.append((start, last))
        start = last + timedelta(days=1)
    return spans


def _fetch(
    client: OpenMeteoClient, url: str, variables: list[str], start: date, end: date
) -> Series:
    for pause in (*RETRY_PAUSES, None):
        try:
            return client.hourly(url, variables, start, end)
        except SourceUnavailableError:
            if pause is None:
                raise
            _sleep(pause)
    raise AssertionError("unreachable")  # pragma: no cover


def weather_frame(series: Series, suffix: str = LEAD_SUFFIX) -> pd.DataFrame:
    """An Open-Meteo hourly response as model variables per UTC hour."""
    index = pd.DatetimeIndex(pd.to_datetime(series["time"], utc=True), name="valid_at")
    columns: dict[str, Any] = {}
    for name, column in VARIABLES.items():
        values = series.get(f"{name}{suffix}")
        if values is None or len(values) != len(index):
            raise SourceUnavailableError(f"Open-Meteo returned no full series for {name}")
        columns[column] = pd.to_numeric(pd.Series(values, index=index), errors="coerce")
    return pd.DataFrame(columns, index=index)


def point_series(
    client: OpenMeteoClient,
    url: str,
    suffix: str,
    cache: Path,
    start: date,
    end: date,
    today: date,
) -> pd.DataFrame:
    """Hourly weather of one point and source from `start` to `end`, cached per year."""
    variables = [f"{name}{suffix}" for name in VARIABLES]
    frames = []
    for first, last in _years(start, end):
        path = cache / f"{first}_{last}.json"
        if path.is_file():
            series: Series = json.loads(path.read_text())
        else:
            series = _fetch(client, url, variables, first, last)
            if last < today - timedelta(days=STABLE_AFTER_DAYS):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(series))
            _sleep(PAUSE_SECONDS)
        frames.append(weather_frame(series, suffix))
    if not frames:
        return pd.DataFrame(columns=list(VARIABLES.values()), dtype=float)
    return pd.concat(frames)


def weather_history(
    http: httpx.Client,
    previous_runs_url: str,
    reanalysis_url: str | None,
    start: date,
    end: date,
    cache: Path,
    today: date,
) -> pd.DataFrame:
    """National weather per hour from `start` to `end`: day-ahead forecasts from
    `DAY_AHEAD_FROM`, reanalysis before (none without `reanalysis_url`)."""
    switch = max(start, DAY_AHEAD_FROM)
    points = {}
    for name, (latitude, longitude, _) in POINTS.items():
        client = OpenMeteoClient(http, latitude, longitude)
        parts = [
            point_series(
                client, previous_runs_url, LEAD_SUFFIX, cache / DAY_AHEAD / name, switch, end, today
            )
        ]
        if reanalysis_url is not None and start < switch:
            before = point_series(
                client, reanalysis_url, "", cache / REANALYSIS / name, start,
                switch - timedelta(days=1), today,
            )  # fmt: skip
            parts.insert(0, before[before.index < pd.Timestamp(switch, tz="UTC")])
        points[name] = pd.concat(parts)
    frame = national(points)
    return frame.dropna(how="all").sort_index()


def read_weather(path: Path) -> pd.DataFrame:
    """A `weather_history` Parquet file as model weather per 15-minute interval."""
    hourly = pd.read_parquet(path)
    hourly.index = pd.DatetimeIndex(pd.to_datetime(hourly.index, utc=True), name="valid_at")
    return per_interval(hourly.sort_index())
