"""What each endpoint answers, as functions of the service.

Routes in `app.py` and `gridcast site-export` call the same functions, so the
site's snapshot files have exactly the shape of live API answers.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from gridcast import __version__
from gridcast.api.chain import MODEL_SOURCE, ForecastService, ServedForecast
from gridcast.api.chain import elia_forecast as chain_elia_forecast
from gridcast.api.quality import error_summary, window_summary
from gridcast.api.schemas import (
    ChargingWindowsOut,
    DailyMetricsOut,
    DayMetricsOut,
    DayScoreOut,
    DayWindowOut,
    DecisionOut,
    DecisionsOut,
    ForecastOut,
    HistoryDay,
    HistoryOut,
    HistorySeries,
    Interval,
    ModelOut,
    Resolution,
    RunsOut,
    SeriesErrorOut,
    SeriesRef,
    SeriesWindowsOut,
    StatusOut,
    StepOut,
    SummaryOut,
    TomorrowOut,
    WindowMetricsOut,
    WindowOut,
    WorkflowRunOut,
)
from gridcast.data.backtest import BACKTEST_SOURCE
from gridcast.data.baseline import NAIVE_SOURCE, NAIVE_VERSION
from gridcast.data.evaluation import ELIA_SOURCE
from gridcast.domain.calendar import day_type
from gridcast.domain.contract import (
    TIMEZONE,
    ForecastRun,
    day_intervals,
    local_date,
    local_day_bounds,
)
from gridcast.domain.windows import Window, pick_windows
from gridcast.errors import (
    ContractViolationError,
    DataValidationError,
    InsufficientDataError,
    SourceUnavailableError,
)

INTERVALS_PER_HOUR = 4
MAX_HISTORY_DAYS = 1_000
DEFAULT_HISTORY_DAYS = 7
# Longest period per resolution, to keep an answer under about 10,000 steps.
MAX_DAYS = {"15min": 14, "hour": 92, "day": MAX_HISTORY_DAYS}
GRIDCAST_SOURCES = (MODEL_SOURCE, BACKTEST_SOURCE)  # in order of preference
WORKFLOWS = ("daily", "train", "watchdog")
# Errors whose message we write ourselves; safe to publish with a run's steps.
PUBLIC_ERRORS = frozenset(
    error.__name__
    for error in (
        SourceUnavailableError,
        ContractViolationError,
        InsufficientDataError,
        DataValidationError,
    )
)
# Forecast routes answer for days from the history endpoints' reach to a week ahead.
MAX_AHEAD_DAYS = 7


def window_length(hours: float) -> int:
    length = round(hours * INTERVALS_PER_HOUR)
    if abs(length - hours * INTERVALS_PER_HOUR) > 1e-9:
        raise HTTPException(422, "hours must be a multiple of 0.25")
    return length


def resolve_day(service: ForecastService, day: str) -> date:
    today = service.today()
    named = {"today": today, "tomorrow": today + timedelta(days=1)}
    if day in named:
        return named[day]
    try:
        target = date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(422, f"not a date: {day}") from exc
    oldest = today - timedelta(days=MAX_HISTORY_DAYS)
    newest = today + timedelta(days=MAX_AHEAD_DAYS)
    if not oldest <= target <= newest:
        raise HTTPException(422, f"day out of range: {oldest} to {newest}")
    return target


# --- forecasts and windows -------------------------------------------------------


def forecast_out(served: ServedForecast) -> ForecastOut:
    return ForecastOut(
        target_day=served.target_day,
        source=served.source,
        model_version=served.model_version,
        method=served.method.value,
        degraded=served.degraded,
        issued_at=served.issued_at,
        intervals=[Interval(**row.model_dump()) for row in served.rows],
    )


def forecast(service: ForecastService, day: str) -> ForecastOut:
    return forecast_out(service.forecast(resolve_day(service, day)))


def elia_forecast(service: ForecastService, day: str) -> ForecastOut:
    """Elia's own forecast for a day, for comparison: day-ahead, most recent or week-ahead."""
    target = resolve_day(service, day)
    run = ForecastRun(target)
    load = service.store.load(*local_day_bounds(target))
    try:
        version, rows = chain_elia_forecast(run, load)
    except InsufficientDataError as exc:
        raise HTTPException(404, str(exc)) from exc
    return ForecastOut(
        target_day=target,
        source=ELIA_SOURCE,
        model_version=version,
        method="stored",
        degraded=False,
        issued_at=None,
        intervals=[Interval(**row.model_dump()) for row in rows],
    )


def _window(window: Window) -> WindowOut:
    return WindowOut(start=window.start, end=window.end, mean_p50_mw=window.mean_mw)


def charging_windows(
    service: ForecastService, day: str, hours: float, count: int
) -> ChargingWindowsOut:
    length = window_length(hours)
    served = service.forecast(resolve_day(service, day))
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


def model(service: ForecastService, ready: bool) -> ModelOut:
    if service.model is None:
        raise HTTPException(404, "no model in this image")
    served = service.model.model
    metadata = {**served.metadata, "margin": served.margin, "config": asdict(served.config)}
    return ModelOut(
        version=service.model.version, api_version=__version__, ready=ready, metadata=metadata
    )


# --- quality ---------------------------------------------------------------------


def _yesterday(service: ForecastService) -> date:
    return service.today() - timedelta(days=1)


def summary(service: ForecastService, days: int) -> SummaryOut:
    end = _yesterday(service)
    start = end - timedelta(days=days - 1)
    series = error_summary(service.store.scores(start, end))
    return SummaryOut(start=start, end=end, series=[SeriesErrorOut(**vars(s)) for s in series])


def window_metrics(service: ForecastService, days: int, hours: float) -> WindowMetricsOut:
    length = window_length(hours)
    end = _yesterday(service)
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


def _period(service: ForecastService, days: int | None) -> tuple[date, date]:
    """Measured days up to yesterday: the last `days`, or since our first forecast."""
    end = _yesterday(service)
    if days is None:
        firsts = [service.store.first_forecast_day(s) for s in GRIDCAST_SOURCES]
        known = [d for d in firsts if d is not None]
        first = min(known) if known else end - timedelta(days=DEFAULT_HISTORY_DAYS - 1)
        days = (end - first).days + 1
    days = max(1, min(days, MAX_HISTORY_DAYS))
    return end - timedelta(days=days - 1), end


def gridcast_series(index: pd.DataFrame) -> dict[date, SeriesRef]:
    """Per day, the forecast the site shows as ours: the newest complete live model
    forecast, else the newest complete backtest one.

    `index` has one row per stored series: target_day, source, model_version,
    intervals, issued_at.
    """
    if index.empty:
        return {}
    chosen: dict[date, SeriesRef] = {}
    for source in reversed(GRIDCAST_SOURCES):  # the preferred source overwrites
        rows = index[index["source"] == source].sort_values("issued_at")
        for row in rows.to_dict("records"):
            day: date = row["target_day"]
            if row["intervals"] == len(day_intervals(day)):
                chosen[day] = SeriesRef(
                    source=source,
                    model_version=str(row["model_version"]),
                    backtest=source == BACKTEST_SOURCE,
                )
    return chosen


def daily_metrics(service: ForecastService, days: int | None) -> DailyMetricsOut:
    start, end = _period(service, days)
    scores = service.store.scores(start, end)
    refs = gridcast_series(service.store.forecast_series(start, end))
    by_day: dict[date, list[DayScoreOut]] = {}
    if not scores.empty:
        for row in scores.to_dict("records"):
            by_day.setdefault(row["target_day"], []).append(
                DayScoreOut(
                    source=str(row["source"]),
                    model_version=str(row["model_version"]),
                    mae=float(row["mae"]),
                    rmse=float(row["rmse"]),
                    coverage=_float(row["coverage"]),
                    pinball=_float(row["pinball"]),
                )
            )
    out = [
        DayMetricsOut(
            day=day,
            day_type=day_type(day).value,
            gridcast=refs.get(day),
            series=by_day.get(day, []),
        )
        for day in _days(start, end)
    ]
    return DailyMetricsOut(
        start=start,
        end=end,
        live_since=service.store.first_forecast_day(MODEL_SOURCE),
        days=out,
    )


# --- history ---------------------------------------------------------------------


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _float(value: Any) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


def _number(value: Any) -> float | None:
    return None if value is None or pd.isna(value) else round(float(value), 1)


def _values(series: pd.Series) -> list[float | None]:
    return [_number(v) for v in series.to_numpy()]


def _latest_per_interval(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per interval: the newest issued."""
    rows = rows.sort_values("issued_at").drop_duplicates("interval_start", keep="last")
    return rows.set_index("interval_start")[["p10", "p50", "p90"]]


def _history_frame(
    service: ForecastService, start: date, end: date, refs: Mapping[date, SeriesRef]
) -> pd.DataFrame:
    """Every 15-minute interval of the period: measured load and each forecast series."""
    index = pd.DatetimeIndex([t for day in _days(start, end) for t in day_intervals(day)])
    load = service.store.load(local_day_bounds(start)[0], local_day_bounds(end)[1])
    load = load.reindex(index)
    frame = pd.DataFrame(index=index)
    frame["measured"] = load["load_mw"]
    for quantile in ("p10", "p50", "p90"):
        frame[f"elia_day_ahead_{quantile}"] = load[f"day_ahead_{quantile}"]
    frame["elia_week_ahead_p50"] = load["week_ahead_p50"]

    forecasts = service.store.forecast_range(start, end)
    columns = [f"{key}_{q}" for key in ("gridcast", "naive") for q in ("p10", "p50", "p90")]
    frame[columns] = np.nan
    if forecasts.empty:
        return frame
    naive = forecasts[
        (forecasts["source"] == NAIVE_SOURCE) & (forecasts["model_version"] == NAIVE_VERSION)
    ]
    if not naive.empty:
        values = _latest_per_interval(naive).reindex(index)
        frame[["naive_p10", "naive_p50", "naive_p90"]] = values.to_numpy()
    if refs:
        keys = pd.DataFrame(
            [(day, ref.source, ref.model_version) for day, ref in refs.items()],
            columns=["target_day", "source", "model_version"],
        )
        picked = forecasts.merge(keys, on=["target_day", "source", "model_version"])
        values = _latest_per_interval(picked).reindex(index)
        frame[["gridcast_p10", "gridcast_p50", "gridcast_p90"]] = values.to_numpy()
    return frame


def _aggregate(
    frame: pd.DataFrame, resolution: Resolution
) -> tuple[list[datetime], pd.DataFrame, pd.DataFrame | None]:
    """Means per step, and for days the highest 15-minute value."""
    if resolution == "15min":
        return list(pd.DatetimeIndex(frame.index).to_pydatetime()), frame, None
    if resolution == "hour":
        means = frame.groupby(pd.DatetimeIndex(frame.index).floor("h")).mean()
        return list(pd.DatetimeIndex(means.index).to_pydatetime()), means, None
    local = pd.DatetimeIndex(frame.index).tz_convert(TIMEZONE)
    days = pd.Index([stamp.date() for stamp in local], name="day")
    means = frame.groupby(days).mean()
    peaks = frame.groupby(days).max()
    stamps = [local_day_bounds(day)[0] for day in means.index]
    return stamps, means, peaks


def _resolution(days: int, resolution: Resolution | None) -> Resolution:
    if resolution is None:
        resolution = "15min" if days <= 7 else "hour" if days <= 31 else "day"
    if days > MAX_DAYS[resolution]:
        raise HTTPException(
            422, f"{resolution} resolution covers at most {MAX_DAYS[resolution]} days"
        )
    return resolution


def history(
    service: ForecastService, days: int | None, resolution: Resolution | None
) -> HistoryOut:
    start, end = _period(service, days)
    step = _resolution((end - start).days + 1, resolution)
    forecasts_index = service.store.forecast_series(start, end)
    refs = gridcast_series(forecasts_index)
    frame = _history_frame(service, start, end, refs)
    stamps, means, peaks = _aggregate(frame, step)

    def series(key: str, columns: Iterable[str], band: bool) -> HistorySeries:
        p50, *_ = columns
        return HistorySeries(
            key=key,
            p50=_values(means[p50]),
            p10=_values(means[f"{key}_p10"]) if band else None,
            p90=_values(means[f"{key}_p90"]) if band else None,
            peak=_values(peaks[p50]) if peaks is not None else None,
        )

    out_series = [
        series("measured", ["measured"], band=False),
        series("gridcast", ["gridcast_p50"], band=True),
        series("elia_day_ahead", ["elia_day_ahead_p50"], band=True),
        series("elia_week_ahead", ["elia_week_ahead_p50"], band=False),
        series("naive", ["naive_p50"], band=True),
    ]
    scores = service.store.scores(start, end)
    return HistoryOut(
        start=start,
        end=end,
        resolution=step,
        live_since=service.store.first_forecast_day(MODEL_SOURCE),
        timestamps=stamps,
        series=out_series,
        days=[_history_day(day, refs.get(day), scores) for day in _days(start, end)],
    )


def _score(scores: pd.DataFrame, day: date, source: str, version: str) -> pd.Series | None:
    if scores.empty:
        return None
    rows = scores[
        (scores["target_day"] == day)
        & (scores["source"] == source)
        & (scores["model_version"] == version)
    ]
    return None if rows.empty else rows.iloc[0]


def _history_day(day: date, ref: SeriesRef | None, scores: pd.DataFrame) -> HistoryDay:
    ours = _score(scores, day, ref.source, ref.model_version) if ref else None
    elia = _score(scores, day, ELIA_SOURCE, "day_ahead")
    naive = _score(scores, day, NAIVE_SOURCE, NAIVE_VERSION)
    return HistoryDay(
        day=day,
        gridcast=ref,
        mae=_number(ours["mae"]) if ours is not None else None,
        coverage=_float(ours["coverage"]) if ours is not None else None,
        elia_mae=_number(elia["mae"]) if elia is not None else None,
        naive_mae=_number(naive["mae"]) if naive is not None else None,
    )


# --- operations ------------------------------------------------------------------


def _workflow(steps: list[Mapping[str, Any]]) -> str:
    named = [s["detail"].get("workflow") for s in steps if (s.get("detail") or {}).get("workflow")]
    if named:
        return str(named[0])
    commands = {s["command"] for s in steps}
    for workflow in ("watchdog", "train"):
        if workflow in commands:
            return workflow
    return "local" if all(s["trigger"] == "local" for s in steps) else "daily"


def public_error(error: object) -> str | None:
    """A step's journalled `Type: message` as shown outside: our own errors in full,
    anything else (driver, library) by its type only, since its text may name hosts or users."""
    if not isinstance(error, str) or not error:
        return None
    name = error.partition(":")[0]
    return error if name in PUBLIC_ERRORS else name


def group_runs(rows: Sequence[Mapping[str, Any]]) -> list[WorkflowRunOut]:
    """Commands of one workflow run (same run URL) as one run; local commands alone."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        key = row["run_url"] or f"local-{row['id']}"
        groups.setdefault(key, []).append(row)
    runs = []
    for steps in groups.values():
        runs.append(
            WorkflowRunOut(
                workflow=_workflow(steps),
                trigger=str(steps[0]["trigger"]),
                status="ok" if all(s["status"] == "ok" for s in steps) else "failed",
                started_at=min(s["started_at"] for s in steps),
                finished_at=max(s["finished_at"] for s in steps),
                run_url=steps[0]["run_url"],
                steps=[
                    StepOut(
                        command=s["command"],
                        status=s["status"],
                        started_at=s["started_at"],
                        finished_at=s["finished_at"],
                        target_day=s["target_day"],
                        error=public_error((s.get("detail") or {}).get("error")),
                    )
                    for s in steps
                ],
            )
        )
    return sorted(runs, key=lambda run: run.started_at)


def runs(service: ForecastService, days: int) -> RunsOut:
    end = service.today()
    start = end - timedelta(days=days - 1)
    rows = service.store.runs(local_day_bounds(start)[0])
    return RunsOut(start=start, end=end, runs=group_runs(rows))


def status(service: ForecastService, lag_minutes: int, run_days: int = 30) -> StatusOut:
    now = service.now()
    today = local_date(now)
    store = service.store
    latest = store.latest_measured()
    cutoff = ForecastRun.issued_on(now).data_cutoff
    fresh = latest is not None and latest >= cutoff - timedelta(minutes=lag_minutes)
    tomorrow = today + timedelta(days=1)
    run = ForecastRun(tomorrow)
    complete = [s for s in store.stored_forecasts(tomorrow) if s.complete(run)]
    complete.sort(key=lambda s: (s.source != MODEL_SOURCE, -s.issued_at.timestamp()))
    since = store.unattended_since()
    recent = runs(service, run_days).runs
    last = {run.workflow: run for run in recent}
    return StatusOut(
        generated_at=now,
        today=today,
        latest_measured=latest,
        load_fresh=fresh,
        tomorrow=TomorrowOut(
            target_day=tomorrow,
            source=complete[0].source,
            model_version=complete[0].model_version,
            issued_at=complete[0].issued_at,
        )
        if complete
        else None,
        serving_model=service.model.version if service.model else None,
        live_since=store.first_forecast_day(MODEL_SOURCE),
        unattended_since=since,
        days_unattended=(now - since).days if since and since <= now else 0,
        last_runs=[last[w] for w in (*WORKFLOWS, *sorted(set(last) - set(WORKFLOWS))) if w in last],
    )


def decisions(service: ForecastService, limit: int) -> DecisionsOut:
    return DecisionsOut(
        decisions=[
            DecisionOut(
                decided_at=row["decided_at"],
                kind=row["kind"],
                model_version=row["model_version"],
                features=row["features"],
                summary=row["summary"],
                detail=row["detail"] or {},
                run_url=row["run_url"],
            )
            for row in service.store.decisions(limit)
        ]
    )
