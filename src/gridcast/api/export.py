"""`gridcast site-export`: the site's snapshot, written by the same functions as the API.

Every file holds the body the live API returns for one request, and `index.json`
maps each request (path and query) to its file. The site reads the API through its
proxy when the cluster is up and these files otherwise, with one data layer.
Day-ahead prices (/v1/prices/*) exist only here: the live API answers them with 404
and the site falls back to these files.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from gridcast import __version__
from gridcast.api import views
from gridcast.api.chain import ForecastService
from gridcast.api.prices import OneFetch, PriceFetch
from gridcast.api.schemas import Resolution
from gridcast.errors import GridcastError
from gridcast.settings import Settings

log = logging.getLogger(__name__)

INDEX_FILE = "index.json"
META_FILE = "meta.json"
WINDOW_HOURS = (1, 2, 3, 4, 6)  # the session lengths the site offers
WINDOW_COUNT = 3
HISTORY: tuple[tuple[int, Resolution], ...] = (  # Forecast page ranges
    (1, "15min"),
    (3, "15min"),
    (7, "15min"),
    (30, "hour"),
    (90, "day"),
)
QUALITY_DAYS = 1_000  # daily scores for every period the Quality page offers
RUN_DAYS = 30


@dataclass(frozen=True)
class Request:
    path: str  # API path with query, e.g. /v1/history?days=7&resolution=15min
    file: str
    answer: Callable[[], BaseModel]


def requests(
    service: ForecastService, settings: Settings, prices: PriceFetch | None = None
) -> list[Request]:
    lag = settings.watchdog_max_load_lag_minutes
    found = [
        Request("/v1/forecasts/tomorrow", "forecasts/tomorrow.json",
                partial(views.forecast, service, "tomorrow")),
        Request("/v1/forecasts/tomorrow/elia", "forecasts/tomorrow-elia.json",
                partial(views.elia_forecast, service, "tomorrow")),
        Request("/v1/status", "status.json", partial(views.status, service, lag)),
        Request(f"/v1/runs?days={RUN_DAYS}", "runs.json", partial(views.runs, service, RUN_DAYS)),
        Request("/v1/decisions", "decisions.json", partial(views.decisions, service, 100)),
        Request("/v1/metrics/daily", "metrics/daily.json",
                partial(views.daily_metrics, service, None)),
        Request("/v1/history?resolution=day", "history/all.json",
                partial(views.history, service, None, "day")),
    ]  # fmt: skip
    for hours in WINDOW_HOURS:
        found += [
            Request(
                f"/v1/charging-windows/tomorrow?hours={hours}&count={WINDOW_COUNT}",
                f"charging-windows/tomorrow-{hours}h.json",
                partial(views.charging_windows, service, "tomorrow", hours, WINDOW_COUNT),
            ),
            Request(
                f"/v1/metrics/charging-windows?days=14&hours={hours}",
                f"metrics/charging-windows-{hours}h.json",
                partial(views.window_metrics, service, 14, hours),
            ),
        ]
    for days, resolution in HISTORY:
        found.append(
            Request(
                f"/v1/history?days={days}&resolution={resolution}",
                f"history/{days}d.json",
                partial(views.history, service, days, resolution),
            )
        )
    if service.model is not None:
        found.append(Request("/v1/model", "model.json", partial(views.model, service, True)))
    if prices is not None:
        today = service.today()
        tomorrow = today + timedelta(days=1)
        fetch = OneFetch(prices, today, tomorrow)  # one request for both days
        for name, day in (("today", today), ("tomorrow", tomorrow)):
            found.append(
                Request(f"/v1/prices/{name}", f"prices/{name}.json", partial(fetch.day, day))
            )
    return found


def _write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, separators=(",", ":")) + "\n")


def export(
    service: ForecastService, settings: Settings, out: Path, prices: PriceFetch | None = None
) -> dict[str, Any]:
    """Write every answer the site needs; a request the service cannot answer is left out
    and listed under `missing`, as the API would have answered it with an error.
    With `prices`, today's and tomorrow's day-ahead prices are written too."""
    index: dict[str, str] = {}
    missing: dict[str, str] = {}
    for request in requests(service, settings, prices):
        try:
            body = request.answer()
        except (GridcastError, HTTPException) as exc:
            reason = exc.detail if isinstance(exc, HTTPException) else str(exc)
            log.warning("%s: %s", request.path, reason)
            missing[request.path] = str(reason)
            continue
        _write(out / request.file, body.model_dump(mode="json"))
        index[request.path] = request.file
    meta = {
        "exported_at": datetime.now(UTC).isoformat(),
        "generated_for": service.today().isoformat(),
        "gridcast_version": __version__,
        "serving_model": service.model.version if service.model else None,
        "files": len(index),
        "missing": missing,
    }
    _write(out / INDEX_FILE, index)
    _write(out / META_FILE, meta)
    return meta
