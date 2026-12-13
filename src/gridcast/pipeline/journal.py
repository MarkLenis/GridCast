"""`gridcast journal decision|gate|run`: what workflows record for the site and the API.

- `gate`: the gate verdict of a `train` run, read from its gate.json, as a decision.
- `decision`: any other lifecycle decision (promoted, rolled_back) with a one-line summary.
- `run`: a workflow outcome that no tracked command records, such as `train`.
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from gridcast.modeling.commands import GATE_FILE, SCORES_FILE
from gridcast.settings import get_settings
from gridcast.storage import repository
from gridcast.storage.db import make_engine
from gridcast.storage.runs import record, run_url_from_env

KINDS = ("gate_passed", "gate_rejected", "registered", "promoted", "rolled_back")
CHAMPION_CHECK = "not_worse_than_champion"


def _read_json(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text())
    return document


def gate_decision(evaluation: Path) -> dict[str, Any]:
    """Decision row for a gate verdict: the first failed check says why, else the
    comparison with the champion (or the skill check for a first model)."""
    gate = _read_json(evaluation / GATE_FILE)
    scores = _read_json(evaluation / SCORES_FILE)
    checks = gate["checks"]
    failed = [c for c in checks if not c["ok"]]
    by_name = {c["name"]: c for c in checks}
    shown = failed[0] if failed else by_name.get(CHAMPION_CHECK) or checks[-1]
    overall = scores["slices"]["all"]
    numbers = {
        key: round(float(overall[key]), 4)
        for key in ("mae_model", "skill_naive", "skill_elia_week_ahead", "coverage_model")
        if key in overall
    }
    return {
        "kind": "gate_passed" if gate["passed"] else "gate_rejected",
        "features": str(gate.get("features") or scores["feature_set"]),
        "summary": f"{shown['name']}: {shown['detail']}",
        "detail": {
            "gate_kind": gate.get("kind"),
            "champion_features": gate.get("champion_features"),
            "backtest_end": str(scores["end"]),
            "backtest_weeks": scores["weeks"],
            "numbers": numbers,
            "checks": checks,
        },
    }


def _write_decision(engine: Engine, values: dict[str, Any]) -> None:
    with engine.begin() as conn:
        repository.record_decision(
            conn, decided_at=datetime.now(UTC), run_url=run_url_from_env(), **values
        )


def _with_engine(args: argparse.Namespace, action: Any) -> int:
    engine = make_engine(get_settings())
    try:
        action(args, engine)
    finally:
        engine.dispose()
    return 0


def _gate(args: argparse.Namespace, engine: Engine) -> None:
    values = gate_decision(args.evaluation)
    values["model_version"] = args.model_version
    _write_decision(engine, values)
    print(json.dumps({k: values[k] for k in ("kind", "features", "summary")}))


def _decision(args: argparse.Namespace, engine: Engine) -> None:
    if args.if_changed:
        with engine.connect() as conn:
            latest = repository.latest_decision(conn, args.kind)
        if latest is not None and latest["model_version"] == args.model_version:
            print(json.dumps({"kind": args.kind, "skipped": f"already {args.model_version}"}))
            return
    values = {
        "kind": args.kind,
        "model_version": args.model_version,
        "features": args.features,
        "summary": args.summary,
        "detail": {},
    }
    _write_decision(engine, values)
    print(json.dumps(values))


def _run(args: argparse.Namespace, engine: Engine) -> None:
    started = args.started_at or datetime.now(UTC)
    record(engine, args.command_name, args.status, started, {})
    print(json.dumps({"command": args.command_name, "status": args.status}))


def register(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    journal = commands.add_parser("journal", help="record decisions and workflow runs")
    actions = journal.add_subparsers(dest="action", required=True)

    gate = actions.add_parser("gate", help="record a gate verdict from gate.json")
    gate.add_argument("--evaluation", type=Path, required=True, help="folder with gate.json")
    gate.add_argument("--model-version", help="registered version, when it was registered")
    gate.set_defaults(handler=lambda a: _with_engine(a, _gate))

    decision = actions.add_parser("decision", help="record a lifecycle decision")
    decision.add_argument("--kind", choices=KINDS, required=True)
    decision.add_argument("--model-version")
    decision.add_argument("--features")
    decision.add_argument("--summary", required=True, help="one line with the numbers")
    decision.add_argument(
        "--if-changed",
        action="store_true",
        help="skip when the newest decision of this kind has the same model version",
    )
    decision.set_defaults(handler=lambda a: _with_engine(a, _decision))

    run = actions.add_parser("run", help="record a workflow outcome")
    run.add_argument("--command", dest="command_name", required=True, help="e.g. train")
    run.add_argument("--status", choices=("ok", "failed"), required=True)
    run.add_argument("--started-at", type=datetime.fromisoformat)
    run.set_defaults(handler=lambda a: _with_engine(a, _run))
