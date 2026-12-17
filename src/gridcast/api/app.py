"""HTTP layer: routes, API key check and the 503 answer."""

import logging
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from gridcast import __version__
from gridcast.api import views
from gridcast.api.chain import ForecastService
from gridcast.api.schemas import (
    ChargingWindowsOut,
    DailyMetricsOut,
    DecisionsOut,
    ForecastOut,
    Health,
    HistoryOut,
    ModelOut,
    Resolution,
    RunsOut,
    StatusOut,
    SummaryOut,
    WindowMetricsOut,
)
from gridcast.api.serving_model import ServingModel, trial_forecast
from gridcast.errors import GridcastError, StoreUnavailableError
from gridcast.settings import Settings

log = logging.getLogger(__name__)

DAY_PATTERN = r"^(today|tomorrow|\d{4}-\d{2}-\d{2})$"
DayParam = Annotated[
    str, Path(pattern=DAY_PATTERN, description="YYYY-MM-DD, today or tomorrow (Brussels)")
]
PeriodDays = Annotated[
    int | None,
    Query(ge=1, le=views.MAX_HISTORY_DAYS, description="days up to yesterday; default all"),
]


def model_problem(model: ServingModel | None) -> str | None:
    """Why the pod is not ready, or None: the model must load and pass a trial forecast."""
    if model is None:
        return "no model in this image"
    try:
        trial_forecast(model.model)
    except Exception as exc:  # whatever breaks the trial, the pod must not take traffic
        log.warning("trial forecast failed: %r", exc)
        return f"trial forecast failed: {type(exc).__name__}"
    return None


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

    app = FastAPI(title="GridCast", version=__version__)
    v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_key)])

    @app.middleware("http")
    async def api_version(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers["X-API-Version"] = __version__
        return response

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
        return views.forecast(service, day)

    @v1.get("/forecasts/{day}/elia", response_model=ForecastOut, responses={404: {"model": Health}})
    def elia_forecast(day: DayParam) -> ForecastOut:
        """Elia's own forecast for the day, to compare with ours; not a fallback answer."""
        return views.elia_forecast(service, day)

    @v1.get("/charging-windows/{day}", response_model=ChargingWindowsOut)
    def charging_windows(
        day: DayParam,
        hours: Annotated[float, Query(gt=0, le=12, description="session length")] = 3.0,
        count: Annotated[int, Query(ge=1, le=10)] = settings.window_count,
    ) -> ChargingWindowsOut:
        return views.charging_windows(service, day, hours, count)

    @v1.get("/model", response_model=ModelOut, responses={404: {"model": Health}})
    def model() -> ModelOut:
        return views.model(service, ready=problem is None)

    @v1.get("/metrics/summary", response_model=SummaryOut)
    def summary(
        days: Annotated[int, Query(ge=1, le=366)] = settings.summary_days,
    ) -> SummaryOut:
        return views.summary(service, days)

    @v1.get("/metrics/charging-windows", response_model=WindowMetricsOut)
    def window_metrics(
        days: Annotated[int, Query(ge=1, le=92)] = settings.window_metric_days,
        hours: Annotated[float, Query(gt=0, le=12)] = 3.0,
    ) -> WindowMetricsOut:
        return views.window_metrics(service, days, hours)

    @v1.get("/metrics/daily", response_model=DailyMetricsOut)
    def daily_metrics(days: PeriodDays = None) -> DailyMetricsOut:
        """Scores of every series per measured day, and which forecast was ours."""
        return views.daily_metrics(service, days)

    @v1.get("/history", response_model=HistoryOut)
    def history(
        days: PeriodDays = None,
        resolution: Annotated[
            Resolution | None,
            Query(description="default 15min up to 7 days, hour up to 31, else day"),
        ] = None,
    ) -> HistoryOut:
        """Measured load and every forecast series over measured days, as means per step."""
        return views.history(service, days, resolution)

    @v1.get("/runs", response_model=RunsOut)
    def runs(days: Annotated[int, Query(ge=1, le=92)] = 30) -> RunsOut:
        """Workflow runs of the daily cycle, training and the watchdog, with their steps."""
        return views.runs(service, days)

    @v1.get("/status", response_model=StatusOut)
    def status() -> StatusOut:
        """Freshness, tomorrow's forecast, the latest runs and days without intervention."""
        return views.status(service, settings.watchdog_max_load_lag_minutes)

    @v1.get("/decisions", response_model=DecisionsOut)
    def decisions(limit: Annotated[int, Query(ge=1, le=500)] = 100) -> DecisionsOut:
        """Gate verdicts, promotions and rollbacks, latest first."""
        return views.decisions(service, limit)

    app.include_router(v1)
    return app
