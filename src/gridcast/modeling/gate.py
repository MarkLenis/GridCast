"""Promotion gate: rules a candidate's backtest must pass before it may serve.

1. Sane output: every day complete, P10 <= P50 <= P90, values in a physical range.
2. Beats naive: skill score against "same slot a week ago" above zero.
3. Calibrated interval: P10-P90 coverage within a band around 80 %.
4. Not worse than the champion: MAE on the same days at most `mae_tolerance` higher,
   judged on at least `min_common_days` days.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from gridcast.domain.contract import ForecastRun, check_forecast
from gridcast.domain.metrics import (
    ACTUAL,
    MODEL,
    NAIVE,
    P10,
    P50,
    P90,
    coverage,
    daily_mae,
    local_days,
    mae,
    scorable,
    skill_score,
)
from gridcast.errors import ContractViolationError
from gridcast.modeling.training import to_quantile_forecasts


@dataclass(frozen=True)
class GateRules:
    mae_tolerance: float = 0.01
    coverage_min: float = 0.70
    coverage_max: float = 0.90
    min_common_days: int = 28
    load_min_mw: float = 3_000.0
    load_max_mw: float = 20_000.0


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class GateDecision:
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        return all(check.ok for check in self.checks)


def evaluate_gate(
    candidate: pd.DataFrame, rules: GateRules, champion_daily_mae: pd.Series | None = None
) -> GateDecision:
    """Judge a candidate's backtest results; the champion's MAE is given per local day."""
    return GateDecision(
        (
            _sane_output(candidate, rules),
            _beats_naive(candidate),
            _calibrated(candidate, rules),
            _not_worse_than_champion(candidate, champion_daily_mae, rules),
        )
    )


def _sane_output(results: pd.DataFrame, rules: GateRules) -> Check:
    quantiles = results[[P10, P50, P90]]
    if quantiles.isna().any().any():
        return Check("sane_output", False, f"{int(quantiles.isna().sum().sum())} missing values")
    low, high = float(quantiles.min().min()), float(quantiles.max().max())
    if low < rules.load_min_mw or high > rules.load_max_mw:
        return Check("sane_output", False, f"values {low:.0f}..{high:.0f} MW out of range")
    days = local_days(pd.DatetimeIndex(results.index))
    try:
        for day, rows in quantiles.groupby(days):
            check_forecast(ForecastRun(day), to_quantile_forecasts(rows))
    except (ContractViolationError, ValueError) as exc:
        return Check("sane_output", False, str(exc))
    return Check("sane_output", True, f"{days.nunique()} complete days, {low:.0f}..{high:.0f} MW")


def _beats_naive(results: pd.DataFrame) -> Check:
    rows = scorable(results)
    if rows.empty:
        return Check("beats_naive", False, "no scorable intervals")
    model, naive = mae(rows[ACTUAL], rows[P50]), mae(rows[ACTUAL], rows[NAIVE])
    skill = skill_score(model, naive)
    return Check(
        "beats_naive", skill > 0, f"skill {skill:.3f} (MAE {model:.1f} vs naive {naive:.1f} MW)"
    )


def _calibrated(results: pd.DataFrame, rules: GateRules) -> Check:
    rows = scorable(results)
    share = coverage(rows[ACTUAL], rows[P10], rows[P90]) if len(rows) else float("nan")
    ok = bool(rules.coverage_min <= share <= rules.coverage_max)
    band = f"{rules.coverage_min:.2f}..{rules.coverage_max:.2f}"
    return Check("calibrated_interval", ok, f"P10-P90 coverage {share:.3f}, allowed {band}")


def _not_worse_than_champion(
    results: pd.DataFrame, champion: pd.Series | None, rules: GateRules
) -> Check:
    name = "not_worse_than_champion"
    if champion is None:
        return Check(name, True, "no champion yet")
    candidate = daily_mae(results)[MODEL]
    common = candidate.index.intersection(champion.dropna().index)
    if len(common) < rules.min_common_days:
        return Check(
            name,
            False,
            f"{len(common)} days in common with the champion, need {rules.min_common_days}",
        )
    mine, theirs = float(np.mean(candidate[common])), float(np.mean(champion[common]))
    limit = theirs * (1 + rules.mae_tolerance)
    return Check(
        name,
        mine <= limit,
        f"MAE {mine:.1f} vs champion {theirs:.1f} MW on {len(common)} days, limit {limit:.1f}",
    )
