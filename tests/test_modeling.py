from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gridcast.domain.contract import day_intervals
from gridcast.domain.features import build_features, load_cutoff
from gridcast.domain.metrics import ACTUAL, NAIVE, P10, P50, P90, coverage, daily_mae
from gridcast.errors import InsufficientDataError
from gridcast.modeling import training
from gridcast.modeling.gate import GateRules, evaluate_gate
from gridcast.modeling.history import LOAD, last_complete_day
from gridcast.modeling.model import QuantileModel, TrainConfig
from gridcast.modeling.training import backtest, forecast_day, train, training_set
from tests.synthetic import results_for, synthetic_history

FIRST = date(2025, 9, 1)
CONFIG = TrainConfig(num_boost_round=60, min_data_in_leaf=50, calibration_days=14)


@pytest.fixture(scope="module")
def history() -> pd.DataFrame:
    return synthetic_history(FIRST, 200)


@pytest.fixture(scope="module")
def end(history: pd.DataFrame) -> date:
    return last_complete_day(history[LOAD])


@pytest.fixture(scope="module")
def model(history: pd.DataFrame, end: date) -> QuantileModel:
    return train(history[LOAD], end, 1, CONFIG)


def test_training_set_window(history: pd.DataFrame, end: date) -> None:
    features, target = training_set(history[LOAD], end, 1)
    days = pd.DatetimeIndex(features.index).tz_convert("Europe/Brussels").normalize()
    assert days.min().date() == FIRST + timedelta(days=28)
    assert days.max().date() == end
    assert target.notna().all()
    assert len(features) == len(target)


def test_training_set_errors(history: pd.DataFrame) -> None:
    with pytest.raises(InsufficientDataError, match="no measured load"):
        training_set(history[LOAD] * np.nan, date(2026, 1, 1), 1)
    with pytest.raises(InsufficientDataError, match="no training days"):
        training_set(history[LOAD], FIRST + timedelta(days=10), 1)


def test_train_needs_room_for_calibration(history: pd.DataFrame) -> None:
    with pytest.raises(InsufficientDataError, match="calibration"):
        train(history[LOAD], FIRST + timedelta(days=35), 1, CONFIG)


def test_model_metadata(model: QuantileModel, end: date) -> None:
    assert model.metadata["trained_through"] == end
    assert model.metadata["trained_from"] == FIRST + timedelta(days=28)
    assert model.margin > -1_000


def test_predictions_are_ordered(model: QuantileModel, history: pd.DataFrame, end: date) -> None:
    predicted = model.predict(build_features(history[LOAD], [end]))
    assert list(predicted.columns) == [P10, P50, P90]
    assert (predicted[P10] <= predicted[P50]).all()
    assert (predicted[P50] <= predicted[P90]).all()


def test_save_and_load(model: QuantileModel, history: pd.DataFrame, tmp_path: Path) -> None:
    model.save(tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == {"model.json", "p10.txt", "p50.txt", "p90.txt"}
    loaded = QuantileModel.load(tmp_path)
    features = build_features(history[LOAD], [date(2026, 3, 1)])
    pd.testing.assert_frame_equal(loaded.predict(features), model.predict(features))
    assert loaded.config == model.config
    assert loaded.margin == model.margin


def test_training_is_reproducible(model: QuantileModel, history: pd.DataFrame, end: date) -> None:
    again = train(history[LOAD], end, 1, CONFIG)
    features = build_features(history[LOAD], [end])
    pd.testing.assert_frame_equal(again.predict(features), model.predict(features))


def test_calibration_reaches_target(model: QuantileModel, history: pd.DataFrame) -> None:
    features, target = training_set(history[LOAD], date(2026, 2, 1), 1)
    model.calibrate(features, target, 0.8)
    predicted = model.predict(features)
    assert coverage(target, predicted[P10], predicted[P90]) >= 0.8


def test_forecast_day(model: QuantileModel, history: pd.DataFrame, end: date) -> None:
    rows = forecast_day(model, history[LOAD], end + timedelta(days=2))
    assert [r.interval_start for r in rows] == list(day_intervals(end + timedelta(days=2)))


def test_forecast_day_refuses_without_recent_load(
    model: QuantileModel, history: pd.DataFrame, end: date
) -> None:
    stale = history[LOAD][: pd.Timestamp(day_intervals(end - timedelta(days=40))[0])]
    with pytest.raises(InsufficientDataError, match="load_d2"):
        forecast_day(model, stale, end)


@pytest.fixture(scope="module")
def results(history: pd.DataFrame, end: date) -> pd.DataFrame:
    return backtest(history, end=end, weeks=2, years=1, config=CONFIG)


def test_backtest_covers_every_interval(results: pd.DataFrame, end: date) -> None:
    days = [end - timedelta(days=13 - i) for i in range(14)]
    assert list(results.index) == [t for d in days for t in day_intervals(d)]
    assert results[[ACTUAL, P10, P50, P90, NAIVE]].notna().all().all()


def test_backtest_trains_only_on_load_known_at_first_run(
    history: pd.DataFrame, end: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[date, pd.Timestamp]] = []

    def spy(load: pd.Series, last_day: date, years: int, config: TrainConfig) -> QuantileModel:
        seen.append((last_day, pd.Timestamp(load.index.max())))
        return train(load, last_day, years, config)

    monkeypatch.setattr(training, "train", spy)
    backtest(history, end=end, weeks=1, years=1, config=CONFIG)
    [(last_day, latest)] = seen
    assert latest < pd.Timestamp(load_cutoff(last_day + timedelta(days=2)))


def test_backtest_retrains_every_few_weeks(
    history: pd.DataFrame, end: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[date] = []

    def spy(load: pd.Series, last_day: date, years: int, config: TrainConfig) -> QuantileModel:
        seen.append(last_day)
        return train(load, last_day, years, config)

    monkeypatch.setattr(training, "train", spy)
    results = backtest(history, end=end, weeks=3, years=1, config=CONFIG, retrain_every=2)
    first = end - timedelta(days=20)
    assert seen == [first - timedelta(days=2), first + timedelta(days=12)]
    assert len(results) == len([t for i in range(21) for t in day_intervals(first + timedelta(i))])


def test_parallel_backtest_matches_serial(
    history: pd.DataFrame, end: date, results: pd.DataFrame
) -> None:
    parallel = backtest(history, end=end, weeks=2, years=1, config=CONFIG, workers=2)
    pd.testing.assert_frame_equal(parallel, results)


def test_backtest_rejects_bad_schedule(history: pd.DataFrame, end: date) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        backtest(history, end=end, weeks=1, years=1, config=CONFIG, retrain_every=0)


def test_recency_weights() -> None:
    last = pd.Timestamp("2026-01-01", tz="UTC")
    index = pd.DatetimeIndex([last - pd.Timedelta(days=365.25 * k) for k in (2, 1, 0)])
    weights = TrainConfig(recency_half_life_years=1).weights(index)
    assert weights is not None
    assert weights.tolist() == pytest.approx([0.25, 0.5, 1.0])
    assert TrainConfig().weights(index) is None


def test_tail_quantiles_can_have_their_own_leaf_size() -> None:
    config = TrainConfig(min_data_in_leaf=200, tail_min_data_in_leaf=800, lambda_l2=5.0)
    assert [config.params(q)["min_data_in_leaf"] for q in (0.1, 0.5, 0.9)] == [800, 200, 800]
    assert config.params(0.5)["lambda_l2"] == 5.0
    assert TrainConfig().params(0.1)["min_data_in_leaf"] == 200


def test_config_rejects_bad_values() -> None:
    with pytest.raises(ValueError, match="positive"):
        TrainConfig(recency_half_life_years=0)
    with pytest.raises(ValueError, match="calibration"):
        TrainConfig(calibration="per-hour")
    with pytest.raises(ValueError, match="target"):
        TrainConfig(target="log")


def test_recency_weights_change_the_model(
    model: QuantileModel, history: pd.DataFrame, end: date
) -> None:
    weighted = train(history[LOAD], end, 1, replace(CONFIG, recency_half_life_years=0.05))
    features = build_features(history[LOAD], [end])
    assert not np.allclose(weighted.predict(features)[P50], model.predict(features)[P50])


def test_scaled_calibration(history: pd.DataFrame, end: date, tmp_path: Path) -> None:
    scaled = train(history[LOAD], end, 1, replace(CONFIG, calibration="scaled"))
    features, target = training_set(history[LOAD], end, 1)
    held_out = features.index >= features.index[-14 * 96]
    predicted = scaled.predict(features[held_out])
    assert coverage(target[held_out], predicted[P10], predicted[P90]) >= 0.8
    raw = scaled._raw(features[held_out])
    ratio = (predicted[P90] - predicted[P10]).to_numpy() / (raw[:, 2] - raw[:, 0])
    assert np.median(ratio) == pytest.approx(1 + 2 * scaled.margin)  # unless P50 clips a side
    scaled.save(tmp_path)
    loaded = QuantileModel.load(tmp_path)
    assert loaded.config.calibration == "scaled"
    pd.testing.assert_frame_equal(loaded.predict(features[held_out]), predicted)


def test_residual_target(
    model: QuantileModel, history: pd.DataFrame, end: date, tmp_path: Path
) -> None:
    residual = train(history[LOAD], end, 1, replace(CONFIG, target="residual"))
    features = build_features(history[LOAD], [end])
    predicted = residual.predict(features)
    assert predicted.notna().all().all()
    assert (predicted[P10] <= predicted[P50]).all()
    assert (predicted[P50] <= predicted[P90]).all()
    assert not np.allclose(predicted[P50], model.predict(features)[P50])
    assert np.abs(predicted[P50] - features["load_weekday_mean"]).mean() < 2_000
    residual.save(tmp_path)
    pd.testing.assert_frame_equal(QuantileModel.load(tmp_path).predict(features), predicted)


def test_refit_uses_calibration_days_too(
    model: QuantileModel, history: pd.DataFrame, end: date
) -> None:
    refitted = train(history[LOAD], end, 1, replace(CONFIG, refit=True))
    features, _ = training_set(history[LOAD], end, 1)
    assert refitted.metadata["rows"] == len(features)
    assert model.metadata["rows"] == len(features) - 14 * 96
    assert refitted.margin == train(history[LOAD], end, 1, CONFIG).margin


def test_backtest_beats_naive_and_passes_gate(results: pd.DataFrame) -> None:
    decision = evaluate_gate(results, GateRules(coverage_min=0.6, coverage_max=0.95))
    assert decision.passed, decision.checks


def test_control_model_without_weekday_fails_gate(history: pd.DataFrame, end: date) -> None:
    control = backtest(
        history, end=end, weeks=1, years=1, config=replace(CONFIG, feature_set="no-weekday")
    )
    decision = evaluate_gate(control, GateRules())
    checks = {c.name: c.ok for c in decision.checks}
    assert not decision.passed
    assert checks["beats_naive"] is False


DAYS = [date(2026, 12, 7) + timedelta(days=i) for i in range(7)]


def checks_of(results: pd.DataFrame, champion: pd.Series | None = None) -> dict[str, bool]:
    decision = evaluate_gate(results, GateRules(min_common_days=len(DAYS)), champion)
    return {c.name: c.ok for c in decision.checks}


def test_gate_accepts_good_candidate_without_champion() -> None:
    decision = evaluate_gate(results_for(DAYS), GateRules(coverage_min=0, coverage_max=1))
    assert decision.passed
    assert decision.checks[-1].detail == "no champion yet"


def test_gate_rejects_worse_than_naive() -> None:
    results = results_for(DAYS)
    results[NAIVE] = results[ACTUAL] + 5
    assert checks_of(results)["beats_naive"] is False


def test_gate_rejects_uncalibrated_interval() -> None:
    assert checks_of(results_for(DAYS))["calibrated_interval"] is False  # coverage 1.0


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda r: r.iloc[:-1], "1 intervals missing"),
        (lambda r: r.assign(p50=np.nan), "missing values"),
        (lambda r: r.assign(p90=99_000.0), "out of range"),
        (lambda r: r.assign(p10=r[P50] + 1), "p10 <= p50 <= p90"),
    ],
)
def test_gate_rejects_insane_output(change: object, expected: str) -> None:
    results = change(results_for(DAYS))  # type: ignore[operator]
    check = evaluate_gate(results, GateRules()).checks[0]
    assert check.name == "sane_output"
    assert not check.ok
    assert expected in check.detail


@pytest.mark.parametrize(("champion_mae", "ok"), [(10.0, True), (9.91, True), (9.8, False)])
def test_gate_compares_with_champion(champion_mae: float, ok: bool) -> None:
    champion = pd.Series(champion_mae, index=pd.Index(DAYS))
    assert checks_of(results_for(DAYS), champion)["not_worse_than_champion"] is ok


def test_gate_needs_common_days_with_champion() -> None:
    champion = pd.Series(10.0, index=pd.Index([date(2020, 1, 1)]))
    assert checks_of(results_for(DAYS), champion)["not_worse_than_champion"] is False


def test_gate_needs_enough_common_days_with_champion() -> None:
    champion = pd.Series(1.0, index=pd.Index(DAYS[:2]))  # a better champion on two days only
    check = evaluate_gate(results_for(DAYS), GateRules(), champion).checks[-1]
    assert not check.ok
    assert check.detail == "2 days in common with the champion, need 28"


def test_gate_uses_daily_mae_of_champion_backtest() -> None:
    champion = daily_mae(results_for(DAYS, error=12.0))["model"]
    assert checks_of(results_for(DAYS), champion)["not_worse_than_champion"] is True
