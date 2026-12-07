from datetime import date, timedelta
from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from gridcast.domain.contract import INTERVAL, day_intervals
from gridcast.domain.windows import judge_window, pick_windows, window_means

DAY = date(2026, 12, 8)


def series(values: list[float] | np.ndarray, day: date = DAY) -> pd.Series:
    index = pd.DatetimeIndex(day_intervals(day))
    return pd.Series(np.asarray(values, dtype=float), index=index)


def valley(day: date = DAY) -> pd.Series:
    """Lowest at slot 24, highest at slot 72."""
    slots = np.arange(len(day_intervals(day)))
    return series(10_000 + 2_000 * np.cos((slots - 72) / 96 * 2 * np.pi), day)


def test_window_means_skip_gaps() -> None:
    load = series([1.0] * 96)
    load.iloc[10] = np.nan
    means = window_means(load, 4)
    assert len(means) == 96 - 3 - 4
    assert means.index[0] == load.index[0]
    assert means.iloc[0] == 1.0
    with pytest.raises(ValueError, match="at least one"):
        window_means(load, 0)


def test_pick_lowest_and_highest_without_overlap() -> None:
    load = valley()
    best = pick_windows(load, 12, 3, lowest=True)
    peak = pick_windows(load, 12, 3, lowest=False)
    assert len(best) == len(peak) == 3
    assert best[0].mean_mw < best[1].mean_mw <= best[2].mean_mw
    assert peak[0].mean_mw > peak[1].mean_mw >= peak[2].mean_mw
    assert peak[0].mean_mw > best[0].mean_mw
    for windows in (best, peak):
        assert all(w.end - w.start == 12 * INTERVAL for w in windows)
        starts = sorted(w.start for w in windows)
        assert all(b - a >= timedelta(hours=3) for a, b in pairwise(starts))
    # Centred on the minimum at slot 24: the 3-hour window starts at slot 18 or 19.
    assert best[0].start in {load.index[18], load.index[19]}


def test_pick_returns_fewer_when_the_day_is_short() -> None:
    assert len(pick_windows(valley(), 40, 5, lowest=True)) == 2
    assert pick_windows(valley(), 200, 1, lowest=True) == []


def test_windows_on_dst_days() -> None:
    for day, count in ((date(2026, 3, 29), 92), (date(2026, 10, 25), 100)):
        load = series(np.arange(count, dtype=float), day)
        (best,) = pick_windows(load, 8, 1, lowest=True)
        (peak,) = pick_windows(load, 8, 1, lowest=False)
        assert best.start == load.index[0]
        assert peak.end == load.index[-1] + INTERVAL


def test_judge_perfect_and_wrong_forecast() -> None:
    actual = valley()
    perfect = judge_window(actual, actual, 12)
    assert perfect.regret_mw == 0
    assert perfect.hit
    wrong = judge_window(actual, -actual, 12)
    assert wrong.regret_mw > 1_000
    assert not wrong.hit
    assert wrong.recommended.mean_mw == pytest.approx(wrong.best.mean_mw + wrong.regret_mw)


def test_hit_needs_half_overlap() -> None:
    actual = valley()
    best = judge_window(actual, actual, 8).best.start
    position = list(actual.index).index(best)
    for shift, hit in ((4, True), (5, False)):
        forecast = series(np.full(96, 20_000.0))
        forecast.iloc[position + shift : position + shift + 8] = 0
        assert judge_window(actual, forecast, 8).hit is hit
