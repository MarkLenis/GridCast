"""Glue between the `train` workflow and Azure ML: job spec, reference model, tags, summary.

Pure functions over YAML templates and JSON documents; the workflow feeds them the
output of `az ml` commands, and tests feed them files.
"""

import json
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from gridcast.modeling.commands import GATE_FILE, SCORES_FILE
from gridcast.modeling.model import METADATA_FILE

PIPELINE_FILE = "pipeline.yml"
STAGE_TAG = "stage"
CHAMPION = "champion"
CHALLENGER = "challenger"
# Slice metrics copied into model tags, so the registry list shows them side by side.
TAGGED_SCORES = {
    "mae": "mae_model",
    "skill_naive": "skill_naive",
    "skill_elia_week_ahead": "skill_elia_week_ahead",
    "coverage": "coverage_model",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(path.read_text())
    return document


def _dump_yaml(document: Mapping[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(dict(document), sort_keys=False, width=100))


def render_job(
    template: Path,
    out: Path,
    *,
    history: str,
    environment: str,
    compute: str,
    experiment: str,
    features: str,
    champion: str | None = None,
    tags: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Pin the template's inputs, environment and compute; write it with its components to `out`.

    `template` is the `azureml/` folder; the result is submitted with
    `az ml job create --file <out>/pipeline.yml`.
    """
    job = _load_yaml(template / PIPELINE_FILE)
    job["experiment_name"] = experiment
    job["settings"]["default_compute"] = f"azureml:{compute}"
    job["inputs"]["history"]["path"] = history
    job["inputs"]["features"] = features
    job["tags"] = {**job.get("tags", {}), **(tags or {})}
    if champion is not None:
        job["jobs"]["gate"]["inputs"]["champion"] = {"type": "custom_model", "path": champion}
    if out.exists():
        shutil.rmtree(out)
    for step in job["jobs"].values():
        component = _load_yaml(template / step["component"])
        component["environment"] = environment
        _dump_yaml(component, out / step["component"])
    _dump_yaml(job, out / PIPELINE_FILE)
    return job


def _version(model: Mapping[str, Any]) -> int:
    return int(model["version"])


def reference_model(models: Iterable[Mapping[str, Any]]) -> str | None:
    """The model a candidate must not be worse than: the newest champion, else the newest version.

    `models` is the output of `az ml model list --name <model>`. Until promotion
    exists, every registered version passed the gate, so the newest one is the bar.
    """
    versions = list(models)
    if not versions:
        return None
    champions = [m for m in versions if (m.get("tags") or {}).get(STAGE_TAG) == CHAMPION]
    best = max(champions or versions, key=_version)
    return f"azureml:{best['name']}:{best['version']}"


def _read_json(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text())
    return document


def model_tags(evaluation: Path, model: Path, extra: Mapping[str, str]) -> dict[str, str]:
    """Registry tags: stage, lineage (data, commit, job), training window and backtest scores."""
    scores = _read_json(evaluation / SCORES_FILE)
    decision = _read_json(evaluation / GATE_FILE)
    overall = scores["slices"]["all"]
    metadata = _read_json(model / METADATA_FILE)
    tags = {
        STAGE_TAG: CHALLENGER,
        "gate_kind": str(decision["kind"]),
        "shadow": str(decision["shadow"]),
        "features": str(scores["feature_set"]),
        "backtest_end": str(scores["end"]),
        "backtest_weeks": str(scores["weeks"]),
        "trained_through": str(metadata["trained_through"]),
        "history_sha256": str(metadata["history_sha256"]),
        "gridcast_version": str(metadata["gridcast_version"]),
    }
    tags.update(
        {tag: f"{overall[key]:.3g}" for tag, key in TAGGED_SCORES.items() if key in overall}
    )
    tags.update(extra)
    return tags


def summary(evaluation: Path) -> str:
    """Markdown for the workflow page: gate checks and backtest scores per slice."""
    decision = _read_json(evaluation / GATE_FILE)
    scores = _read_json(evaluation / SCORES_FILE)
    verdict = "passed" if decision["passed"] else "rejected"
    lines = [
        f"### Gate {verdict}",
        "",
        f"Features `{scores['feature_set']}`, {scores['weeks']} weeks to {scores['end']}; "
        f"{decision['kind']} against `{decision['champion_features'] or 'nothing'}`, "
        f"MAE tolerance {decision['mae_tolerance']:.0%}, shadow {decision['shadow']}.",
        "",
        "| Check | OK | Detail |",
        "|---|---|---|",
        *(
            f"| {c['name']} | {'yes' if c['ok'] else 'no'} | {c['detail']} |"
            for c in decision["checks"]
        ),
        "",
        "| Slice | MAE | Skill vs naive | Skill vs Elia week-ahead | P10-P90 coverage |",
        "|---|---|---|---|---|",
    ]
    columns = {"mae_model": ".0f", "skill_naive": "+.2f", "skill_elia_week_ahead": "+.2f"}
    columns["coverage_model"] = ".2f"
    for name, values in scores["slices"].items():
        cells = ("" if k not in values else format(values[k], f) for k, f in columns.items())
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
