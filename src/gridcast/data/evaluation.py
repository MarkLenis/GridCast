"""Daily scores of every forecast series against measured load.

Series: our stored forecasts (naive, models) plus Elia's day-ahead and week-ahead
forecasts as benchmarks. A day is scored once all its intervals are measured.

Each score is computed once and kept: later corrections to the measured load do
not rescore a day, so a series' history is not shifted by data revisions. In the
daily schedule a day completes with Elia's ods001 batch, so scores use its values.
Every score stores which state of the load it used (`load_updated_at`).
"""

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Connection

from gridcast.domain.contract import QUANTILES, day_intervals, local_date, local_day_bounds
from gridcast.domain.metrics import coverage, mae, pinball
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
    observed, median = pd.Series(actual), pd.Series(p50)
    pinball_loss = band_coverage = None
    if p10 is not None and p90 is not None:
        low, high = pd.Series(p10), pd.Series(p90)
        quantiles = zip(QUANTILES, (low, median, high), strict=True)
        pinball_loss = float(np.mean([pinball(observed, pred, q) for q, pred in quantiles]))
        band_coverage = coverage(observed, low, high)
    return Score(
        intervals=len(actual),
        mae=mae(observed, median),
        rmse=float(np.sqrt(((observed - median) ** 2).mean())),
        pinball=pinball_loss,
        coverage=band_coverage,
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
    load_version = {"load_updated_at": repository.load_updated_at(conn, *local_day_bounds(day))}
    rows = []

    forecasts = repository.read_forecasts(conn, day)
    for (source, version), series in forecasts.groupby(["source", "model_version"]):
        series = series.set_index("interval_start").reindex(actuals.index)
        if series["p50"].isna().any():
            continue
        result = score(actual, *(series[c].to_numpy() for c in ("p50", "p10", "p90")))
        rows.append(
            {
                "target_day": day,
                "source": source,
                "model_version": version,
                **asdict(result),
                **load_version,
            }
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
                    **load_version,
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
                    **load_version,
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
