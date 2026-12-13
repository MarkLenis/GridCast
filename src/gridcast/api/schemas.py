"""Response bodies; the OpenAPI schema is built from these."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

Resolution = Literal["15min", "hour", "day"]


class Interval(BaseModel):
    interval_start: datetime = Field(description="UTC start of the 15-minute interval")
    p10: float
    p50: float
    p90: float


class ForecastOut(BaseModel):
    target_day: date = Field(description="Belgian local day")
    source: str = Field(description="model, elia or naive")
    model_version: str
    method: str = Field(description="stored, computed or cached")
    degraded: bool = Field(description="true when not served by the current model")
    issued_at: datetime | None
    intervals: list[Interval] = Field(description="92, 96 or 100 intervals, P10/P50/P90 in MW")


class WindowOut(BaseModel):
    start: datetime
    end: datetime
    mean_p50_mw: float


class ChargingWindowsOut(BaseModel):
    target_day: date
    hours: float
    source: str
    model_version: str
    degraded: bool
    best: list[WindowOut] = Field(description="lowest expected load, best first")
    peak: list[WindowOut] = Field(description="highest expected load, to avoid")


class ModelOut(BaseModel):
    version: str = Field(description="served model version (Azure ML registry)")
    api_version: str = Field(description="API release (semver); also the X-API-Version header")
    ready: bool
    metadata: dict[str, object]


class SeriesErrorOut(BaseModel):
    source: str
    model_version: str
    days: int
    mae: float
    rmse: float
    coverage: float | None
    pinball: float | None
    skill_vs_naive: float | None
    mae_by_day_type: dict[str, float]


class SummaryOut(BaseModel):
    start: date
    end: date
    series: list[SeriesErrorOut]


class SeriesWindowsOut(BaseModel):
    source: str
    model_version: str
    days: int
    mean_regret_mw: float = Field(
        description="measured load in the recommended window minus the best window, MW"
    )
    hit_rate: float = Field(description="share of days the windows overlap by half or more")


class DayWindowOut(BaseModel):
    day: date
    source: str
    model_version: str
    recommended_start: datetime
    best_start: datetime
    regret_mw: float
    hit: bool


class WindowMetricsOut(BaseModel):
    start: date
    end: date
    hours: float
    series: list[SeriesWindowsOut]
    days: list[DayWindowOut]


class SeriesRef(BaseModel):
    source: str = Field(description="model (live) or backtest (computed after the fact)")
    model_version: str
    backtest: bool


class HistorySeries(BaseModel):
    key: str = Field(
        description="measured, gridcast, elia_day_ahead, elia_week_ahead or naive; "
        "gridcast is our model's forecast of each day, live where it exists, else backtest"
    )
    p50: list[float | None] = Field(description="P50 (measured: load), mean over the step, MW")
    p10: list[float | None] | None = None
    p90: list[float | None] | None = None
    peak: list[float | None] | None = Field(
        default=None, description="day resolution: highest 15-minute P50 of the day"
    )


class HistoryDay(BaseModel):
    day: date
    gridcast: SeriesRef | None = Field(description="which forecast the gridcast series shows")
    mae: float | None = Field(description="MAE of the gridcast series against measured load")
    coverage: float | None = Field(description="share of measured load inside its P10-P90")
    elia_mae: float | None = Field(description="MAE of Elia's day-ahead forecast")
    naive_mae: float | None


class HistoryOut(BaseModel):
    start: date
    end: date
    resolution: Resolution
    live_since: date | None = Field(description="first day our model forecast live")
    timestamps: list[datetime] = Field(description="UTC start of each step")
    series: list[HistorySeries]
    days: list[HistoryDay]


class DayScoreOut(BaseModel):
    source: str
    model_version: str
    mae: float
    rmse: float
    coverage: float | None
    pinball: float | None


class DayMetricsOut(BaseModel):
    day: date
    day_type: str = Field(description="workday, weekend or holiday")
    gridcast: SeriesRef | None
    series: list[DayScoreOut]


class DailyMetricsOut(BaseModel):
    start: date
    end: date
    live_since: date | None
    days: list[DayMetricsOut]


class StepOut(BaseModel):
    command: str
    status: str = Field(description="ok or failed")
    started_at: datetime
    finished_at: datetime
    target_day: date | None
    error: str | None


class WorkflowRunOut(BaseModel):
    workflow: str = Field(description="daily, train, watchdog or local")
    trigger: str = Field(description="schedule, manual or local")
    status: str = Field(description="ok when every step ended ok, else failed")
    started_at: datetime
    finished_at: datetime
    run_url: str | None
    steps: list[StepOut]


class RunsOut(BaseModel):
    start: date
    end: date
    runs: list[WorkflowRunOut] = Field(description="oldest first")


class TomorrowOut(BaseModel):
    target_day: date
    source: str
    model_version: str
    issued_at: datetime


class StatusOut(BaseModel):
    generated_at: datetime
    today: date
    latest_measured: datetime | None = Field(description="newest interval with measured load")
    load_fresh: bool = Field(description="measured load reaches the last data cutoff")
    tomorrow: TomorrowOut | None = Field(
        description="the newest complete forecast stored for tomorrow"
    )
    serving_model: str | None = Field(description="model version this API serves")
    live_since: date | None
    unattended_since: datetime | None = Field(
        description="since when every run started on schedule"
    )
    days_unattended: int
    last_runs: list[WorkflowRunOut] = Field(description="latest run of each workflow")


class DecisionOut(BaseModel):
    decided_at: datetime
    kind: str = Field(description="gate_passed, gate_rejected, promoted or rolled_back")
    model_version: str | None
    features: str | None
    summary: str
    detail: dict[str, object]
    run_url: str | None


class DecisionsOut(BaseModel):
    decisions: list[DecisionOut] = Field(description="latest first")


class PricesOut(BaseModel):
    day: date = Field(description="Belgian local day")
    zone: str = Field(description="bidding zone, e.g. BE")
    unit: str = Field(description="EUR/MWh")
    source: str = Field(description="attribution for the data (CC BY 4.0)")
    fetched_at: datetime = Field(description="when the prices were read from the source")
    timestamps: list[datetime] = Field(
        description="UTC start of each step; 15 minutes: 92, 96 or 100 steps a day"
    )
    price: list[float | None] = Field(description="day-ahead price per step, EUR/MWh")


class Health(BaseModel):
    status: str
    detail: str | None = None
