"""Quality over recent days: forecast errors per series and charging-window hits.

Series are our stored forecasts (models, naive) and Elia's day-ahead and
week-ahead forecasts. Skill is 1 - MAE / MAE of naive on the days both have.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from gridcast.api.store import Store
from gridcast.data.baseline import NAIVE_SOURCE
from gridcast.data.evaluation import ELIA_SOURCE
from gridcast.domain.calendar import day_type
from gridcast.domain.contract import ForecastRun, local_day_bounds
from gridcast.domain.metrics import skill_score
from gridcast.domain.windows import WindowOutcome, judge_window

# Elia benchmarks judged on windows: day-ahead (upper bar) and week-ahead (fair rival).
ELIA_WINDOW_SERIES = {"day_ahead": "day_ahead_p50", "week_ahead": "week_ahead_p50"}


@dataclass(frozen=True)
class SeriesError:
    source: str
    model_version: str
    days: int
    mae: float
    rmse: float
    coverage: float | None
    pinball: float | None
    skill_vs_naive: float | None
    mae_by_day_type: dict[str, float]


@dataclass(frozen=True)
class DayWindow:
    day: date
    source: str
    model_version: str
    outcome: WindowOutcome


@dataclass(frozen=True)
class SeriesWindows:
    source: str
    model_version: str
    days: int
    mean_regret_mw: float
    hit_rate: float


def _mean(values: pd.Series) -> float | None:
    known = values.dropna()
    return float(known.mean()) if len(known) else None


def error_summary(scores: pd.DataFrame) -> list[SeriesError]:
    """Mean daily scores per series, with skill against naive on shared days."""
    if scores.empty:
        return []
    frame = scores.assign(day_type=[day_type(d).value for d in scores["target_day"]])
    naive = frame[frame["source"] == NAIVE_SOURCE].groupby("target_day")["mae"].mean()
    summary = []
    for (source, version), rows in frame.groupby(["source", "model_version"], sort=True):
        shared = rows[rows["target_day"].isin(naive.index)]
        skill = None
        if source != NAIVE_SOURCE and len(shared):
            reference = float(naive.loc[shared["target_day"]].mean())
            skill = skill_score(float(shared["mae"].mean()), reference)
        summary.append(
            SeriesError(
                source=str(source),
                model_version=str(version),
                days=len(rows),
                mae=float(rows["mae"].mean()),
                rmse=float(np.sqrt((rows["rmse"] ** 2).mean())),
                coverage=_mean(rows["coverage"]),
                pinball=_mean(rows["pinball"]),
                skill_vs_naive=skill,
                mae_by_day_type={
                    str(kind): float(group["mae"].mean())
                    for kind, group in rows.groupby("day_type", sort=True)
                },
            )
        )
    return summary


def day_windows(store: Store, day: date, length: int) -> list[DayWindow]:
    """Window outcome of every complete series for a measured day; empty until measured."""
    run = ForecastRun(day)
    frame = store.load(*local_day_bounds(day)).reindex(pd.DatetimeIndex(run.intervals))
    actual = frame["load_mw"]
    if actual.isna().any():
        return []
    candidates: dict[tuple[str, str], pd.Series] = {}
    for stored in store.stored_forecasts(day):
        if stored.complete(run):
            p50 = pd.Series(
                [row.p50 for row in stored.rows],
                index=pd.DatetimeIndex([row.interval_start for row in stored.rows]),
            )
            candidates.setdefault((stored.source, stored.model_version), p50)
    for version, column in ELIA_WINDOW_SERIES.items():
        if frame[column].notna().all():
            candidates[(ELIA_SOURCE, version)] = frame[column]
    return [
        DayWindow(day, source, version, judge_window(actual, forecast, length))
        for (source, version), forecast in sorted(candidates.items())
    ]


def window_summary(
    store: Store, last_day: date, days: int, length: int
) -> tuple[list[SeriesWindows], list[DayWindow]]:
    """Per-series mean regret and hit rate over the measured days up to `last_day`."""
    outcomes = [
        outcome
        for offset in range(days)
        for outcome in day_windows(store, last_day - timedelta(days=offset), length)
    ]
    grouped: dict[tuple[str, str], list[WindowOutcome]] = {}
    for item in outcomes:
        grouped.setdefault((item.source, item.model_version), []).append(item.outcome)
    summary = [
        SeriesWindows(
            source=source,
            model_version=version,
            days=len(results),
            mean_regret_mw=float(np.mean([r.regret_mw for r in results])),
            hit_rate=float(np.mean([r.hit for r in results])),
        )
        for (source, version), results in sorted(grouped.items())
    ]
    return summary, sorted(outcomes, key=lambda item: (item.day, item.source, item.model_version))
