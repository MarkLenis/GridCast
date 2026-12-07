"""HTTP layer: routes, API key check and the 503 answer."""

import logging
import secrets
from dataclasses import asdict
from datetime import date, timedelta
from typing import Annotated

import pandas as pd
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse

from gridcast import __version__
from gridcast.api.chain import ForecastService, ServedForecast
from gridcast.api.quality import error_summary, window_summary
from gridcast.api.schemas import (
    ChargingWindowsOut,
    DayWindowOut,
    ForecastOut,
    Health,
    Interval,
    ModelOut,
    SeriesErrorOut,
    SeriesWindowsOut,
    SummaryOut,
    WindowMetricsOut,
    WindowOut,
)
from gridcast.api.serving_model import ServingModel, trial_forecast
from gridcast.domain.windows import Window, pick_windows
from gridcast.errors import GridcastError, StoreUnavailableError
from gridcast.settings import Settings

log = logging.getLogger(__name__)

DAY_PATTERN = r"^(today|tomorrow|\d{4}-\d{2}-\d{2})$"
DayParam = Annotated[
    str, Path(pattern=DAY_PATTERN, description="YYYY-MM-DD, today or tomorrow (Brussels)")
]
INTERVALS_PER_HOUR = 4


def model_problem(model: ServingModel | None) -> str | None:
    """Why the pod is not ready, or None: the model must load and pass a trial forecast."""
    if model is None:
        return "no model in this image"
    try:
        trial_forecast(model.model)
    except Exception as exc:  # whatever breaks the trial, the pod must not take traffic
        return f"trial forecast failed: {exc!r}"
    return None


def window_length(hours: float) -> int:
    length = round(hours * INTERVALS_PER_HOUR)
    if abs(length - hours * INTERVALS_PER_HOUR) > 1e-9:
        raise HTTPException(422, "hours must be a multiple of 0.25")
    return length


def _window(window: Window) -> WindowOut:
    return WindowOut(start=window.start, end=window.end, mean_p50_mw=window.mean_mw)


def _forecast_out(served: ServedForecast) -> ForecastOut:
    return ForecastOut(
        target_day=served.target_day,
        source=served.source,
        model_version=served.model_version,
        method=served.method.value,
        degraded=served.degraded,
        issued_at=served.issued_at,
        intervals=[Interval(**row.model_dump()) for row in served.rows],
    )


def create_app(service: ForecastService, settings: Settings) -> FastAPI:
    problem = model_problem(service.model)
    if problem:
        log.warning("not ready: %s", problem)
    retry_after = {"Retry-After": str(settings.api_retry_after_seconds)}

    def require_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
        if settings.api_key is None:
            return
        expected = settings.api_key.get_secret_value()
        if x_api_key is None or not secrets.compare_digest(x_api_key, expected):
            raise HTTPException(401, "missing or wrong X-API-Key")

    def resolve(day: str) -> date:
        today = service.today()
        named = {"today": today, "tomorrow": today + timedelta(days=1)}
        if day in named:
            return named[day]
        try:
            return date.fromisoformat(day)
        except ValueError as exc:
            raise HTTPException(422, f"not a date: {day}") from exc

    app = FastAPI(title="GridCast", version=__version__)
    v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_key)])

    @app.exception_handler(GridcastError)
    def unavailable(_: Request, exc: GridcastError) -> JSONResponse:
        if not isinstance(exc, StoreUnavailableError):
            log.warning("%s", exc)
        return JSONResponse({"detail": str(exc)}, status_code=503, headers=retry_after)

    @app.get("/healthz", response_model=Health, tags=["health"])
    def healthz() -> Health:
        return Health(status="ok")

    @app.get(
        "/readyz",
        response_model=Health,
        responses={503: {"model": Health}},
        tags=["health"],
    )
    def readyz() -> Health | JSONResponse:
        if problem:
            body = Health(status="not ready", detail=problem).model_dump()
            return JSONResponse(body, status_code=503)
        return Health(status="ready")

    @v1.get("/forecasts/{day}", response_model=ForecastOut)
    def forecast(day: DayParam) -> ForecastOut:
        return _forecast_out(service.forecast(resolve(day)))

    @v1.get("/charging-windows/{day}", response_model=ChargingWindowsOut)
    def charging_windows(
        day: DayParam,
        hours: Annotated[float, Query(gt=0, le=12, description="session length")] = 3.0,
        count: Annotated[int, Query(ge=1, le=10)] = settings.window_count,
    ) -> ChargingWindowsOut:
        length = window_length(hours)
        served = service.forecast(resolve(day))
        p50 = pd.Series(
            [row.p50 for row in served.rows],
            index=pd.DatetimeIndex([row.interval_start for row in served.rows]),
        )
        return ChargingWindowsOut(
            target_day=served.target_day,
            hours=length / INTERVALS_PER_HOUR,
            source=served.source,
            model_version=served.model_version,
            degraded=served.degraded,
            best=[_window(w) for w in pick_windows(p50, length, count, lowest=True)],
            peak=[_window(w) for w in pick_windows(p50, length, count, lowest=False)],
        )

    @v1.get("/model", response_model=ModelOut, responses={404: {"model": Health}})
    def model() -> ModelOut:
        if service.model is None:
            raise HTTPException(404, "no model in this image")
        served = service.model.model
        metadata = {**served.metadata, "margin": served.margin, "config": asdict(served.config)}
        return ModelOut(version=service.model.version, ready=problem is None, metadata=metadata)

    @v1.get("/metrics/summary", response_model=SummaryOut)
    def summary(
        days: Annotated[int, Query(ge=1, le=366)] = settings.summary_days,
    ) -> SummaryOut:
        end = service.today() - timedelta(days=1)
        start = end - timedelta(days=days - 1)
        series = error_summary(service.store.scores(start, end))
        return SummaryOut(start=start, end=end, series=[SeriesErrorOut(**vars(s)) for s in series])

    @v1.get("/metrics/charging-windows", response_model=WindowMetricsOut)
    def window_metrics(
        days: Annotated[int, Query(ge=1, le=92)] = settings.window_metric_days,
        hours: Annotated[float, Query(gt=0, le=12)] = 3.0,
    ) -> WindowMetricsOut:
        length = window_length(hours)
        end = service.today() - timedelta(days=1)
        series, outcomes = window_summary(service.store, end, days, length)
        return WindowMetricsOut(
            start=end - timedelta(days=days - 1),
            end=end,
            hours=length / INTERVALS_PER_HOUR,
            series=[SeriesWindowsOut(**vars(s)) for s in series],
            days=[
                DayWindowOut(
                    day=item.day,
                    source=item.source,
                    model_version=item.model_version,
                    recommended_start=item.outcome.recommended.start,
                    best_start=item.outcome.best.start,
                    regret_mw=item.outcome.regret_mw,
                    hit=item.outcome.hit,
                )
                for item in outcomes
            ],
        )

    app.include_router(v1)
    return app
