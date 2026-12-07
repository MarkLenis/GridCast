"""Charging windows: the stretches of a day with the lowest and highest load.

A window is a run of consecutive 15-minute intervals; its value is the mean
load over them. Recommended windows come from a forecast; once the day is
measured, a recommendation is judged against the best window in hindsight.
"""

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from gridcast.domain.contract import INTERVAL


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime
    mean_mw: float


@dataclass(frozen=True)
class WindowOutcome:
    """How a recommended window did against the best window of the measured day."""

    recommended: Window  # mean_mw is the measured load in the recommended window
    best: Window
    regret_mw: float
    hit: bool  # the two windows overlap by at least half their length


def window_means(load: pd.Series, length: int) -> pd.Series:
    """Mean of each run of `length` consecutive intervals, indexed by its first interval.

    `load` is indexed by UTC interval start and must hold consecutive intervals;
    a window touching a missing value is left out.
    """
    if length < 1:
        raise ValueError("window length must be at least one interval")
    values = load.sort_index()
    means = values.rolling(length, min_periods=length).mean().shift(-(length - 1))
    return means.dropna()


def _window(start: pd.Timestamp, length: int, mean: float) -> Window:
    first = start.to_pydatetime()
    return Window(start=first, end=first + length * INTERVAL, mean_mw=float(mean))


def pick_windows(load: pd.Series, length: int, count: int, *, lowest: bool) -> list[Window]:
    """Up to `count` non-overlapping windows with the lowest (or highest) mean load."""
    means = window_means(load, length)
    order = np.argsort(means.to_numpy() if lowest else -means.to_numpy(), kind="stable")
    starts = pd.DatetimeIndex(means.index)
    taken: list[int] = []
    for position in order.tolist():
        if len(taken) == count:
            break
        if all(abs(starts[position] - starts[other]) >= length * INTERVAL for other in taken):
            taken.append(position)
    return [_window(starts[i], length, means.iloc[i]) for i in taken]


def judge_window(actual: pd.Series, forecast: pd.Series, length: int) -> WindowOutcome:
    """Regret (MW) and hit of the lowest-load window picked from `forecast`.

    `actual` must cover every interval of the day.
    """
    (picked,) = pick_windows(forecast, length, 1, lowest=True)
    measured = window_means(actual, length)
    (best,) = pick_windows(actual, length, 1, lowest=True)
    got = float(measured.loc[pd.Timestamp(picked.start)])
    shift = abs(picked.start - best.start) // INTERVAL
    return WindowOutcome(
        recommended=Window(picked.start, picked.end, got),
        best=best,
        regret_mw=got - best.mean_mw,
        hit=2 * max(0, length - shift) >= length,
    )
