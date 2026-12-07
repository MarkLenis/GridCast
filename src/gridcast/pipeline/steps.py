"""Pipeline steps run by Azure ML: backtest, gate, train.

Each step calls the same `gridcast` command a laptop would, then logs its numbers
to the job. A rejected candidate is a normal outcome, not a failed step: the gate
step records the decision and the train step skips, so the pipeline stays green
and the `train` workflow decides on registration from `gate.json`.
"""

import json
import shutil
from pathlib import Path
from typing import Any

from gridcast.modeling.commands import GATE_FILE, RESULTS_FILE, SCORES_FILE
from gridcast.modeling.model import METADATA_FILE
from gridcast.pipeline.tracking import Tracker, metric_name

# Inside a registered model: the backtest and gate evidence it was admitted on,
# used as the champion's side of the comparison in the next run.
EVIDENCE_DIR = "backtest"
SKIPPED_FILE = "SKIPPED"


def _gridcast(*argv: str) -> int:
    from gridcast import cli  # the CLI imports this module's command group

    return cli.main(list(argv))


def _read_json(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text())
    return document


def gate_passed(evaluation: Path) -> bool:
    return bool(_read_json(evaluation / GATE_FILE)["passed"])


def backtest(history: Path, out: Path, features: str, tracker: Tracker) -> int:
    code = _gridcast(
        "backtest", "--history", str(history), "--features", features, "--out", str(out)
    )
    if code != 0:
        return code
    scores = _read_json(out / SCORES_FILE)
    tracker.params(
        {"feature_set": scores["feature_set"], "end": scores["end"], "weeks": scores["weeks"]}
    )
    tracker.metrics(
        {
            metric_name(slice_name, key): value
            for slice_name, values in scores["slices"].items()
            for key, value in values.items()
            if key != "intervals"
        }
    )
    return 0


def gate(candidate: Path, champion: Path | None, out: Path, tracker: Tracker) -> int:
    """Judge a backtest; `champion` is a registered model folder with its evidence."""
    out.mkdir(parents=True, exist_ok=True)
    # Inputs are read-only mounts in Azure ML: the gate writes next to a copy.
    for name in (RESULTS_FILE, SCORES_FILE):
        shutil.copy2(candidate / name, out / name)
    argv = ["gate", "--candidate", str(out)]
    if champion is not None:
        evidence = champion / EVIDENCE_DIR
        if not (evidence / RESULTS_FILE).is_file():
            raise FileNotFoundError(f"champion has no backtest evidence at {evidence}")
        argv += ["--champion", str(evidence)]
    _gridcast(*argv)  # exit code 1 means rejected; gate.json holds the decision
    decision = _read_json(out / GATE_FILE)
    tracker.metrics(
        {
            "gate_passed": float(decision["passed"]),
            **{metric_name("gate", c["name"]): float(c["ok"]) for c in decision["checks"]},
        }
    )
    tracker.tags(
        {
            "gate": "passed" if decision["passed"] else "rejected",
            "champion": "yes" if champion is not None else "none",
            **{metric_name("gate", c["name"]): c["detail"] for c in decision["checks"]},
        }
    )
    return 0


def train(history: Path, evaluation: Path, out: Path, tracker: Tracker) -> int:
    """Train the final model only if the gate passed; keep the evidence inside it."""
    out.mkdir(parents=True, exist_ok=True)
    if not gate_passed(evaluation):
        (out / SKIPPED_FILE).write_text("gate rejected the candidate; no model trained\n")
        tracker.tags({"trained": "no"})
        print("gate rejected the candidate; skipping training")
        return 0
    features = _read_json(evaluation / SCORES_FILE)["feature_set"]
    code = _gridcast("train", "--history", str(history), "--features", features, "--out", str(out))
    if code != 0:
        return code
    shutil.copytree(evaluation, out / EVIDENCE_DIR, dirs_exist_ok=True)
    metadata = _read_json(out / METADATA_FILE)
    tracker.params({f"model.{k}": v for k, v in metadata["config"].items()})
    tracker.metrics({"model_margin_mw": metadata["margin"], "train_rows": metadata["rows"]})
    tracker.tags(
        {
            "trained": "yes",
            "trained_through": metadata["trained_through"],
            "history_sha256": metadata["history_sha256"],
        }
    )
    return 0
