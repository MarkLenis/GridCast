"""Daily scores of every forecast series against measured load.

Series: our stored forecasts (naive, models) plus Elia's day-ahead and week-ahead
forecasts as benchmarks. A day is scored once all its intervals are measured.
"""

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Connection

from gridcast.domain.contract import day_intervals, local_date, local_day_bounds
from gridcast.storage import repository

ELIA_SOURCE = "elia"
# Elia column prefix -> model_version; week-ahead has no band.
ELIA_BENCHMARKS = {"day_ahead": ("day_ahead_p10", "day_ahead_p50", "day_ahead_p90")}
ELIA_POINT_BENCHMARKS = {"week_ahead": "week_ahead_p50"}


@dataclass(frozen=True)
class Score:
    intervals: int
    mae: float
    rmse: float
    pinball: float | None
    coverage: float | None


def score(
    actual: np.ndarray,
    p50: np.ndarray,
    p10: np.ndarray | None = None,
    p90: np.ndarray | None = None,
) -> Score:
    """MAE and RMSE of P50; mean pinball loss and P10-P90 coverage when a band exists."""
    error = actual - p50
    pinball = coverage = None
    if p10 is not None and p90 is not None:
        losses = [
            np.maximum(q * (actual - pred), (q - 1) * (actual - pred)).mean()
            for q, pred in ((0.1, p10), (0.5, p50), (0.9, p90))
        ]
        pinball = float(np.mean(losses))
        coverage = float(((actual >= p10) & (actual <= p90)).mean())
    return Score(
        intervals=len(actual),
        mae=float(np.abs(error).mean()),
        rmse=float(np.sqrt((error**2).mean())),
        pinball=pinball,
        coverage=coverage,
    )


def _day_actuals(conn: Connection, day: date) -> pd.DataFrame | None:
    start, end = local_day_bounds(day)
    frame = repository.read_load(conn, start, end)
    expected = pd.DatetimeIndex(day_intervals(day))
    frame = frame.reindex(expected)
    return None if frame["load_mw"].isna().any() else frame


def score_day(conn: Connection, day: date) -> list[dict[str, Any]]:
    """Scores of all series for `day`, or nothing while actuals are incomplete."""
    actuals = _day_actuals(conn, day)
    if actuals is None:
        return []
    actual = actuals["load_mw"].to_numpy()
    rows = []

    forecasts = repository.read_forecasts(conn, day)
    for (source, version), series in forecasts.groupby(["source", "model_version"]):
        series = series.set_index("interval_start").reindex(actuals.index)
        if series["p50"].isna().any():
            continue
        result = score(actual, *(series[c].to_numpy() for c in ("p50", "p10", "p90")))
        rows.append(
            {"target_day": day, "source": source, "model_version": version, **asdict(result)}
        )

    for version, (low, mid, high) in ELIA_BENCHMARKS.items():
        if actuals[[low, mid, high]].notna().all().all():
            result = score(actual, *(actuals[c].to_numpy() for c in (mid, low, high)))
            rows.append(
                {
                    "target_day": day,
                    "source": ELIA_SOURCE,
                    "model_version": version,
                    **asdict(result),
                }
            )
    for version, column in ELIA_POINT_BENCHMARKS.items():
        if actuals[column].notna().all():
            result = score(actual, actuals[column].to_numpy())
            rows.append(
                {
                    "target_day": day,
                    "source": ELIA_SOURCE,
                    "model_version": version,
                    **asdict(result),
                }
            )
    return rows


def evaluate(conn: Connection, now: datetime) -> list[dict[str, Any]]:
    """Score every past day that has an unscored forecast; idempotent."""
    rows = []
    for day in repository.unscored_days(conn, before=local_date(now)):
        day_rows = score_day(conn, day)
        repository.upsert_scores(conn, day_rows)
        rows.extend(day_rows)
    conn.commit()
    return rows
