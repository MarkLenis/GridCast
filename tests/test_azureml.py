"""Azure ML training pipeline, run offline: steps, job spec, registry glue, snapshot."""

import argparse
import json
import re
import shlex
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
import yaml
from sqlalchemy import Engine

from gridcast import cli
from gridcast.data.frames import load_frame
from gridcast.domain.features import FEATURE_SETS
from gridcast.modeling import commands
from gridcast.modeling.history import read_history
from gridcast.modeling.model import METADATA_FILE, TrainConfig
from gridcast.pipeline import registry, snapshot, steps, tracking
from gridcast.settings import Settings, get_settings
from gridcast.storage import repository
from tests.conftest import elia_records
from tests.synthetic import synthetic_raw

AZUREML = Path(__file__).parents[1] / "azureml"


class RecordingTracker:
    def __init__(self) -> None:
        self.logged: dict[str, dict[str, Any]] = {"metrics": {}, "params": {}, "tags": {}}

    def metrics(self, values: Any) -> None:
        self.logged["metrics"].update(values)

    def params(self, values: Any) -> None:
        self.logged["params"].update(values)

    def tags(self, values: Any) -> None:
        self.logged["tags"].update(values)


@pytest.fixture
def history_file(tmp_path: Path) -> Path:
    path = tmp_path / "ods001.parquet"
    synthetic_raw(date(2025, 9, 1), 150).to_parquet(path)
    return path


@pytest.fixture(autouse=True)
def fast_training(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name, value in {
        "TRAIN_YEARS": "1",
        "BACKTEST_WEEKS": "1",
        "GATE_COVERAGE_MIN": "0.5",
        "GATE_COVERAGE_MAX": "0.99",
        "GATE_MIN_COMMON_DAYS": "7",
    }.items():
        monkeypatch.setenv(f"GRIDCAST_{name}", value)
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)

    def light(settings: Settings, args: argparse.Namespace) -> TrainConfig:
        return TrainConfig(
            feature_set=args.features,
            num_boost_round=100,
            min_data_in_leaf=50,
            calibration_days=14,
            seed=settings.model_seed,
        )

    monkeypatch.setattr(commands, "_config", light)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def run_pipeline(history: Path, root: Path, features: str = "v1") -> RecordingTracker:
    tracker = RecordingTracker()
    assert steps.backtest(history, root / "backtest", features, tracker) == 0
    assert steps.gate(root / "backtest", history, None, root / "evaluation", tracker) == 0
    assert steps.train(history, root / "evaluation", root / "model", tracker) == 0
    return tracker


def gate_against(
    history: Path, root: Path, champion: Path, features: str
) -> tuple[RecordingTracker, dict[str, Any]]:
    tracker = RecordingTracker()
    assert steps.backtest(history, root / "backtest", features, tracker) == 0
    assert steps.gate(root / "backtest", history, champion, root / "evaluation", tracker) == 0
    decision = json.loads((root / "evaluation" / commands.GATE_FILE).read_text())
    return tracker, decision


def check(decision: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(c for c in decision["checks"] if c["name"] == name)
    return found


def test_pipeline_trains_and_keeps_evidence(history_file: Path, tmp_path: Path) -> None:
    tracker = run_pipeline(history_file, tmp_path)

    assert tracker.logged["metrics"]["all/mae_model"] > 0
    assert tracker.logged["metrics"]["gate_passed"] == 1.0
    assert tracker.logged["tags"]["gate"] == "passed"
    assert tracker.logged["tags"]["gate_kind"] == "first"
    assert tracker.logged["tags"]["trained"] == "yes"
    assert tracker.logged["params"]["model.feature_set"] == "v1"
    model = tmp_path / "model"
    assert (model / METADATA_FILE).is_file()
    assert (model / steps.EVIDENCE_DIR / commands.GATE_FILE).is_file()
    assert not (tmp_path / "backtest" / commands.GATE_FILE).exists()  # input left untouched

    tags = registry.model_tags(tmp_path / "evaluation", model, {"commit": "abc"})
    assert tags["stage"] == "challenger"
    assert (tags["gate_kind"], tags["shadow"]) == ("first", "none")
    assert tags["features"] == "v1"
    assert tags["trained_through"] == "2026-01-28"
    assert tags["commit"] == "abc"
    assert float(tags["skill_naive"]) > 0

    text = registry.summary(tmp_path / "evaluation")
    assert text.startswith("### Gate passed")
    assert "first against `nothing`" in text
    assert "| beats_naive | yes |" in text


def test_new_version_is_judged_on_the_same_days(history_file: Path, tmp_path: Path) -> None:
    run_pipeline(history_file, tmp_path / "champion")
    control = tmp_path / "control"
    tracker, decision = gate_against(
        history_file, control, tmp_path / "champion" / "model", "no-weekday"
    )
    assert steps.train(history_file, control / "evaluation", control / "model", tracker) == 0

    assert (decision["kind"], decision["shadow"]) == ("new_version", "required")
    assert decision["champion_features"] == "v1"
    assert decision["passed"] is False
    assert "on 7 days" in check(decision, "not_worse_than_champion")["detail"]
    assert not check(decision, "not_worse_than_champion")["ok"]
    assert tracker.logged["metrics"]["gate_passed"] == 0.0
    assert tracker.logged["tags"]["champion"] == "v1"
    assert tracker.logged["tags"]["trained"] == "no"
    assert not steps.gate_passed(control / "evaluation")
    assert [p.name for p in (control / "model").iterdir()] == [steps.SKIPPED_FILE]
    assert registry.summary(control / "evaluation").startswith("### Gate rejected")


def test_refresh_uses_champion_evidence(
    history_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_pipeline(history_file, tmp_path / "champion")
    champion = tmp_path / "champion" / "model"

    _, few = gate_against(history_file, tmp_path / "few", champion, "v1")
    assert (few["kind"], few["shadow"], few["mae_tolerance"]) == ("refresh", "none", 0.05)
    assert "absolute checks only" in check(few, "not_worse_than_champion")["detail"]
    assert few["passed"] is True

    monkeypatch.setenv("GRIDCAST_GATE_REFRESH_MIN_DAYS", "7")
    get_settings.cache_clear()
    _, compared = gate_against(history_file, tmp_path / "compared", champion, "v1")
    assert "on 7 days" in check(compared, "not_worse_than_champion")["detail"]
    assert compared["passed"] is True
    assert not (tmp_path / "compared" / "evaluation" / steps.CHAMPION_RERUN_DIR).exists()


def test_refresh_needs_champion_evidence(history_file: Path, tmp_path: Path) -> None:
    run_pipeline(history_file, tmp_path / "champion")
    champion = tmp_path / "champion" / "model"
    shutil.rmtree(champion / steps.EVIDENCE_DIR)
    with pytest.raises(FileNotFoundError, match="no backtest evidence"):
        gate_against(history_file, tmp_path / "candidate", champion, "v1")


def test_pipeline_commands_through_cli(
    history_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snap = tmp_path / "history.parquet"
    assert cli.main(["snapshot", "--source", str(history_file), "--out", str(snap)]) == 0
    info = json.loads(capsys.readouterr().out)
    assert re.fullmatch(r"20260128-[0-9a-f]{8}", info["version"])
    for argv in (
        ["backtest", "--history", str(snap), "--out", str(tmp_path / "b")],
        [
            "gate",
            "--candidate",
            str(tmp_path / "b"),
            "--history",
            str(snap),
            "--out",
            str(tmp_path / "e"),
        ],
        ["train", "--history", str(snap), "--evaluation", str(tmp_path / "e")],
    ):
        extra = ["--out", str(tmp_path / "m")] if argv[0] == "train" else []
        assert cli.main(["pipeline", *argv, *extra]) == 0
    capsys.readouterr()

    assert cli.main(["pipeline", "tags", "--evaluation", str(tmp_path / "e"),
                     "--model", str(tmp_path / "m"), "--tag", "job=j1"]) == 0  # fmt: skip
    lines = capsys.readouterr().out.splitlines()
    assert "stage=challenger" in lines
    assert "job=j1" in lines

    assert cli.main(["pipeline", "summary", "--evaluation", str(tmp_path / "e")]) == 0
    assert "### Gate passed" in capsys.readouterr().out


def test_bad_tag_is_rejected() -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        cli.main(["pipeline", "tags", "--evaluation", "e", "--model", "m", "--tag", "novalue"])


# Job spec and component commands


def render(tmp_path: Path, champion: str | None) -> dict[str, Any]:
    return registry.render_job(
        AZUREML,
        tmp_path / "job",
        history="azureml:gridcast-history:20261206-abcdef12",
        environment="azureml:gridcast-train:abc123",
        compute="cpu-cluster",
        experiment="gridcast-train",
        features="v1",
        champion=champion,
        tags={"commit": "abc123"},
    )


def components(root: Path) -> dict[str, dict[str, Any]]:
    job = yaml.safe_load((root / registry.PIPELINE_FILE).read_text())
    return {
        name: yaml.safe_load((root / step["component"]).read_text())
        for name, step in job["jobs"].items()
    }


def test_spec_pins_inputs_and_environment(tmp_path: Path) -> None:
    job = render(tmp_path, "azureml:gridcast:3")
    assert job["inputs"]["history"]["path"] == "azureml:gridcast-history:20261206-abcdef12"
    assert job["jobs"]["gate"]["inputs"]["champion"]["path"] == "azureml:gridcast:3"
    assert job["tags"] == {"commit": "abc123"}
    written = yaml.safe_load((tmp_path / "job" / registry.PIPELINE_FILE).read_text())
    assert written == job
    for component in components(tmp_path / "job").values():
        assert component["environment"] == "azureml:gridcast-train:abc123"

    again = render(tmp_path, None)
    assert "champion" not in again["jobs"]["gate"]["inputs"]


def test_template_is_consistent() -> None:
    job = yaml.safe_load((AZUREML / registry.PIPELINE_FILE).read_text())
    found = components(AZUREML)
    assert set(found) == {"backtest", "gate", "train"}
    references = re.compile(r"\$\{\{parent\.jobs\.(\w+)\.outputs\.(\w+)\}\}")
    for name, step in job["jobs"].items():
        assert set(step["inputs"]) <= set(found[name]["inputs"])
        assert set(step.get("outputs", {})) <= set(found[name]["outputs"])
        for value in step["inputs"].values():
            match = references.fullmatch(str(value))
            if match:
                assert match.group(2) in found[match.group(1)]["outputs"]
    assert set(job["outputs"]) == {"evaluation", "model"}


@pytest.mark.parametrize("with_optional", [True, False])
def test_component_commands_parse(with_optional: bool) -> None:
    parser = cli.build_parser()
    for component in components(AZUREML).values():
        command = component["command"]
        command = re.sub(r"\$\[\[(.*?)\]\]", lambda m: m.group(1) if with_optional else "", command)
        command = command.replace("${{inputs.features}}", "v1")
        command = re.sub(r"\$\{\{(inputs|outputs)\.(\w+)\}\}", r"/mnt/\2", command)
        argv = shlex.split(command)
        assert argv[0] == "gridcast"
        args = parser.parse_args(argv[1:])
        assert args.command == "pipeline"


def test_spec_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "job"
    argv = ["pipeline", "spec", "--history", "azureml:h:1", "--environment", "azureml:e:1",
            "--template", str(AZUREML), "--out", str(out), "--tag", "commit=c"]  # fmt: skip
    assert cli.main(argv) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["out"] == str(out / registry.PIPELINE_FILE)
    assert yaml.safe_load(Path(printed["out"]).read_text())["tags"] == {"commit": "c"}


def test_spec_rejects_unknown_features(tmp_path: Path) -> None:
    """The feature set reaches the job's shell command, so nothing but a known name passes."""
    argv = ["pipeline", "spec", "--history", "azureml:h:1", "--environment", "azureml:e:1",
            "--template", str(AZUREML), "--out", str(tmp_path), "--features", "v1; id"]  # fmt: skip
    with pytest.raises(SystemExit):
        cli.main(argv)
    assert not (tmp_path / registry.PIPELINE_FILE).exists()


def test_train_workflow_offers_the_known_feature_sets() -> None:
    workflow = yaml.safe_load((AZUREML.parent / ".github/workflows/train.yml").read_text())
    # PyYAML reads the key `on` as True.
    features = workflow[True]["workflow_dispatch"]["inputs"]["features"]
    assert features["type"] == "choice"
    assert sorted(features["options"]) == sorted(FEATURE_SETS)


# Reference model


def model(version: int, stage: str | None = None) -> dict[str, Any]:
    return {"name": "gridcast", "version": str(version), "tags": {"stage": stage} if stage else {}}


@pytest.mark.parametrize(
    ("models", "expected"),
    [
        ([], None),
        ([model(1), model(2)], "azureml:gridcast:2"),
        ([model(3, "champion"), model(4, "challenger"), model(10)], "azureml:gridcast:3"),
        ([model(2, "champion"), model(9, "champion")], "azureml:gridcast:9"),
    ],
)
def test_reference_model(models: list[dict[str, Any]], expected: str | None) -> None:
    assert registry.reference_model(models) == expected


def test_reference_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "models.json"
    path.write_text(json.dumps([model(1), model(2, "champion")]))
    assert cli.main(["pipeline", "reference", "--models", str(path)]) == 0
    assert capsys.readouterr().out == "azureml:gridcast:2\n"


# Tracking


class FakeMlflow:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def log_metrics(self, values: dict[str, float]) -> None:
        self.calls.append(("metrics", values))

    def log_params(self, values: dict[str, str]) -> None:
        self.calls.append(("params", values))

    def set_tags(self, values: dict[str, str]) -> None:
        self.calls.append(("tags", values))


def test_mlflow_tracker_skips_non_finite_and_empty() -> None:
    fake = FakeMlflow()
    tracker = tracking.MlflowTracker(fake)
    tracker.metrics({"a": 1.0, "b": float("nan")})
    tracker.metrics({"c": float("inf")})
    tracker.params({"weeks": 8})
    tracker.params({})
    tracker.tags({"gate": True})
    assert fake.calls == [
        ("metrics", {"a": 1.0}),
        ("params", {"weeks": "8"}),
        ("tags", {"gate": "True"}),
    ]


def test_open_tracker(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(tracking.open_tracker(), tracking.NullTracker)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "azureml://example")
    monkeypatch.setattr(
        tracking, "importlib", SimpleNamespace(import_module=lambda _: FakeMlflow())
    )
    assert isinstance(tracking.open_tracker(), tracking.MlflowTracker)
    null = tracking.NullTracker()
    null.metrics({"a": 1.0})
    null.params({"a": 1})
    null.tags({"a": 1})


def test_metric_name() -> None:
    assert tracking.metric_name("peak 17-20h", "mae(model)") == "peak 17-20h/mae_model_"


# Snapshot


def test_snapshot_is_readable_and_versioned_by_content(history_file: Path, tmp_path: Path) -> None:
    first = snapshot.write_snapshot(snapshot.from_export(history_file), tmp_path / "a.parquet")
    written = pd.read_parquet(first.path)
    assert list(written.columns) == snapshot.COLUMNS  # database layout
    assert first.last_day == date(2026, 1, 28)
    pd.testing.assert_frame_equal(
        read_history(first.path), read_history(history_file), check_index_type=False
    )

    again = snapshot.write_snapshot(snapshot.from_export(first.path), tmp_path / "b.parquet")
    assert again.version == first.version

    synthetic_raw(date(2025, 9, 1), 150, seed=1).to_parquet(tmp_path / "changed.parquet")
    changed = snapshot.from_export(tmp_path / "changed.parquet")
    assert snapshot.write_snapshot(changed, tmp_path / "c.parquet").version != first.version


def test_snapshot_from_database(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    database_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    frame = load_frame(elia_records("ods001_2026-11-23_2026-12-07"))
    with engine.begin() as conn:
        repository.upsert_load(conn, frame, "ods001")
    monkeypatch.setenv("GRIDCAST_DATABASE_URL", database_url)
    get_settings.cache_clear()
    out = tmp_path / "history.parquet"
    assert cli.main(["snapshot", "--out", str(out)]) == 0
    info = json.loads(capsys.readouterr().out)

    history = read_history(out)
    assert info["rows"] == len(history) == frame["interval_start"].nunique()
    stored = frame.set_index("interval_start")["load_mw"]
    assert history["load"].to_numpy() == pytest.approx(stored.sort_index().to_numpy(), nan_ok=True)
