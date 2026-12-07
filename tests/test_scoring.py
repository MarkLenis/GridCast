import numpy as np
import pytest

from gridcast.data.evaluation import score


def test_point_forecast_scores() -> None:
    result = score(np.array([10.0, 20.0]), np.array([12.0, 16.0]))
    assert result.intervals == 2
    assert result.mae == pytest.approx(3.0)
    assert result.rmse == pytest.approx(np.sqrt(10.0))
    assert result.pinball is None
    assert result.coverage is None


def test_quantile_scores() -> None:
    actual = np.array([10.0, 20.0])
    p50 = np.array([10.0, 20.0])
    result = score(actual, p50, p50 - 1, np.array([11.0, 19.0]))
    assert result.mae == 0
    assert result.coverage == 0.5
    # Mean losses: P10 0.1, P50 0, P90 (0.1 + 0.9) / 2.
    assert result.pinball == pytest.approx((0.1 + 0.0 + 0.5) / 3)
