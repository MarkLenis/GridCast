"""Pipeline steps run by Azure ML: backtest, gate, train.

Each step calls the same `gridcast` command a laptop would, then logs its numbers
to the job. A rejected candidate is a normal outcome, not a failed step: the gate
step records the decision and the train step skips, so the pipeline stays green
and the `train` workflow decides on registration from `gate.json`.

The gate rules themselves are `modeling.gate`; this module only picks what the
candidate is compared with.
"""

import json
import shutil
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd

from gridcast.domain.metrics import MODEL, daily_mae
from gridcast.modeling.commands import GATE_FILE, RESULTS_FILE, SCORES_FILE
from gridcast.modeling.gate import Check, GateRules, evaluate_gate
from gridcast.modeling.model import METADATA_FILE
from gridcast.pipeline.tracking import Tracker, metric_name
from gridcast.settings import Settings, get_settings

# Inside a registered model: the backtest and gate evidence it was admitted on,
# used as the champion's side of the comparison in the next run.
EVIDENCE_DIR = "backtest"
SKIPPED_FILE = "SKIPPED"
CHAMPION_RERUN_DIR = "champion"
CHAMPION_CHECK = "not_worse_than_champion"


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


def _rules(settings: Settings, tolerance: float) -> GateRules:
    return GateRules(
        mae_tolerance=tolerance,
        coverage_min=settings.gate_coverage_min,
        coverage_max=settings.gate_coverage_max,
        min_common_days=settings.gate_min_common_days,
    )


def _champion_mae(results_dir: Path) -> pd.Series:
    return daily_mae(pd.read_parquet(results_dir / RESULTS_FILE))[MODEL]


def gate(candidate: Path, history: Path, champion: Path | None, out: Path, tracker: Tracker) -> int:
    """Judge a backtest against the gate rules and the champion; `champion` is a model folder.

    - first: no champion, absolute checks only.
    - new_version (other feature set): the champion's feature set is backtested on the
      same weeks and history, so both are judged on identical days; strict tolerance.
      Needs a shadow period before promotion.
    - refresh (same feature set): rerunning it would reproduce the candidate, so the
      candidate is compared with the champion's admitted backtest on common days, with
      a looser tolerance; with too few common days only the absolute checks apply.
    """
    settings = get_settings()
    out.mkdir(parents=True, exist_ok=True)
    for name in (RESULTS_FILE, SCORES_FILE):
        shutil.copy2(candidate / name, out / name)
    scores = _read_json(out / SCORES_FILE)
    results = pd.read_parquet(out / RESULTS_FILE)
    features = str(scores["feature_set"])

    kind, champion_features, override = "first", None, None
    rules = _rules(settings, settings.gate_mae_tolerance)
    champion_mae: pd.Series | None = None
    if champion is not None:
        champion_features = str(_read_json(champion / METADATA_FILE)["config"]["feature_set"])
        if champion_features != features:
            kind = "new_version"
            rerun = out / CHAMPION_RERUN_DIR
            code = _gridcast(
                "backtest", "--history", str(history), "--features", champion_features,
                "--end", str(scores["end"]), "--weeks", str(scores["weeks"]), "--out", str(rerun),
            )  # fmt: skip
            if code != 0:
                return code
            champion_mae = _champion_mae(rerun)
        else:
            kind = "refresh"
            rules = _rules(settings, settings.gate_refresh_mae_tolerance)
            evidence = champion / EVIDENCE_DIR
            if not (evidence / RESULTS_FILE).is_file():
                raise FileNotFoundError(f"champion has no backtest evidence at {evidence}")
            champion_mae = _champion_mae(evidence)
            common = daily_mae(results)[MODEL].index.intersection(champion_mae.dropna().index)
            if len(common) < settings.gate_refresh_min_days:
                champion_mae = None
                override = Check(
                    CHAMPION_CHECK,
                    True,
                    f"refresh: {len(common)} days in common with the champion's backtest, "
                    f"fewer than {settings.gate_refresh_min_days}; absolute checks only",
                )

    checks = list(evaluate_gate(results, rules, champion_mae).checks)
    if override is not None:
        checks = [override if c.name == CHAMPION_CHECK else c for c in checks]
    passed = all(c.ok for c in checks)
    decision = {
        "passed": passed,
        "kind": kind,
        "features": features,
        "champion_features": champion_features,
        "mae_tolerance": rules.mae_tolerance,
        "shadow": "required" if kind == "new_version" else "none",
        "checks": [asdict(c) for c in checks],
    }
    (out / GATE_FILE).write_text(json.dumps(decision, indent=2) + "\n")
    for check in checks:
        print(json.dumps(asdict(check)))
    tracker.metrics(
        {
            "gate_passed": float(passed),
            **{metric_name("gate", c.name): float(c.ok) for c in checks},
        }
    )
    tracker.tags(
        {
            "gate": "passed" if passed else "rejected",
            "gate_kind": kind,
            "champion": champion_features or "none",
            **{metric_name("gate", c.name): c.detail for c in checks},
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
    shutil.copytree(
        evaluation,
        out / EVIDENCE_DIR,
        ignore=shutil.ignore_patterns(CHAMPION_RERUN_DIR),
        dirs_exist_ok=True,
    )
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
