import argparse
import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from gridcast import cli
from gridcast.modeling import commands
from gridcast.modeling.model import QuantileModel, TrainConfig
from gridcast.settings import Settings, get_settings
from tests.synthetic import synthetic_raw

DEFAULT_CONFIG = commands._config


@pytest.fixture
def history_file(tmp_path: Path) -> Path:
    path = tmp_path / "ods001.parquet"
    synthetic_raw(date(2025, 9, 1), 150).to_parquet(path)
    return path


@pytest.fixture(autouse=True)
def fast_training(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("GRIDCAST_TRAIN_YEARS", "1")
    monkeypatch.setenv("GRIDCAST_GATE_COVERAGE_MIN", "0.5")
    monkeypatch.setenv("GRIDCAST_GATE_COVERAGE_MAX", "0.99")
    monkeypatch.setenv("GRIDCAST_GATE_MIN_COMMON_DAYS", "7")

    def light(settings: Settings, args: argparse.Namespace) -> TrainConfig:
        return TrainConfig(
            feature_set=args.features,
            num_boost_round=150,
            min_data_in_leaf=50,
            calibration_days=14,
            seed=settings.model_seed,
        )

    monkeypatch.setattr(commands, "_config", light)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def backtest(history: Path, out: Path, *extra: str) -> int:
    return cli.main(
        ["backtest", "--history", str(history), "--weeks", "1", "--out", str(out), *extra]
    )


def test_backtest_then_gate(
    history_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "v1"
    assert backtest(history_file, out) == 0
    assert "skill_naive" in capsys.readouterr().out
    scores = json.loads((out / commands.SCORES_FILE).read_text())
    assert scores["feature_set"] == "v1"
    assert scores["weeks"] == 1
    assert scores["retrain_every"] == 4
    assert scores["config"]["feature_set"] == "v1"
    assert len(scores["daily"]) == 7
    assert list(scores["monthly"]) == ["2026-01"]
    assert scores["slices"]["all"]["skill_naive"] > 0

    assert cli.main(["gate", "--candidate", str(out)]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["name"] for line in lines] == [
        "sane_output",
        "beats_naive",
        "calibrated_interval",
        "not_worse_than_champion",
    ]
    assert json.loads((out / commands.GATE_FILE).read_text())["passed"] is True


def test_control_model_is_rejected_against_champion(history_file: Path, tmp_path: Path) -> None:
    champion, control = tmp_path / "champion", tmp_path / "control"
    end = "2026-01-20"
    assert backtest(history_file, champion, "--end", end, "--retrain-every", "1") == 0
    assert backtest(history_file, control, "--end", end, "--features", "no-weekday") == 0
    args = ["gate", "--candidate", str(control), "--champion", str(champion)]
    assert cli.main(args) == 1
    decision = json.loads((control / commands.GATE_FILE).read_text())
    failed = {c["name"] for c in decision["checks"] if not c["ok"]}
    assert {"beats_naive", "not_worse_than_champion"} <= failed


def test_train_saves_model(
    history_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "model"
    assert cli.main(["train", "--history", str(history_file), "--out", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["trained_through"] == "2026-01-28"
    model = QuantileModel.load(out)
    assert model.metadata["history_sha256"] == printed["history_sha256"]
    assert model.metadata["gridcast_version"]


def test_default_config_uses_settings_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRIDCAST_MODEL_SEED", "7")
    get_settings.cache_clear()
    config = DEFAULT_CONFIG(get_settings(), argparse.Namespace(features="no-weekday"))
    assert (config.seed, config.feature_set) == (7, "no-weekday")
    assert config.num_boost_round == TrainConfig().num_boost_round


def test_modeling_commands_are_listed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    help_text = capsys.readouterr().out
    assert all(name in help_text for name in ("backtest", "train", "gate"))
