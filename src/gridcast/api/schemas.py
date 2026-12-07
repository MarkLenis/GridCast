"""Response bodies; the OpenAPI schema is built from these."""

from datetime import date, datetime

from pydantic import BaseModel, Field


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
    version: str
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


class Health(BaseModel):
    status: str
    detail: str | None = None
