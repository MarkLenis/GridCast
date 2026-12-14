"""CLI subcommands: `gridcast snapshot` and `gridcast pipeline <action>`."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from gridcast.data.weather_history import read_weather
from gridcast.domain.features import FEATURE_SETS
from gridcast.pipeline import registry, snapshot, steps
from gridcast.pipeline.tracking import open_tracker
from gridcast.settings import get_settings
from gridcast.storage.db import make_engine

AZUREML_DIR = Path("azureml")


def _snapshot(args: argparse.Namespace) -> int:
    if args.source is not None:
        frame = snapshot.from_export(args.source)
    else:
        engine = make_engine(get_settings())
        try:
            with engine.connect() as conn:
                frame = snapshot.from_database(conn)
        finally:
            engine.dispose()
    weather = read_weather(args.weather) if args.weather is not None else None
    result = snapshot.write_snapshot(frame, args.out, weather)
    print(json.dumps(asdict(result), default=str))
    return 0


def _backtest(args: argparse.Namespace) -> int:
    return steps.backtest(args.history, args.out, args.features, open_tracker())


def _gate(args: argparse.Namespace) -> int:
    return steps.gate(args.candidate, args.history, args.champion, args.out, open_tracker())


def _train(args: argparse.Namespace) -> int:
    return steps.train(args.history, args.evaluation, args.out, open_tracker())


def _tag_pairs(pairs: list[str]) -> dict[str, str]:
    tags = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise argparse.ArgumentTypeError(f"expected key=value, got {pair!r}")
        tags[key] = value
    return tags


def _spec(args: argparse.Namespace) -> int:
    settings = get_settings()
    job = registry.render_job(
        args.template,
        args.out,
        history=args.history,
        environment=args.environment,
        compute=settings.aml_compute,
        experiment=settings.aml_experiment,
        features=args.features,
        champion=args.champion or None,
        tags=_tag_pairs(args.tag),
    )
    print(json.dumps({"out": str(args.out / registry.PIPELINE_FILE), "inputs": job["inputs"]}))
    return 0


def _reference(args: argparse.Namespace) -> int:
    source = sys.stdin if args.models == Path("-") else args.models.open()
    with source:
        models: list[dict[str, Any]] = json.load(source)
    print(registry.reference_model(models) or "")
    return 0


def _tags(args: argparse.Namespace) -> int:
    for key, value in registry.model_tags(
        args.evaluation, args.model, _tag_pairs(args.tag)
    ).items():
        print(f"{key}={value}")
    return 0


def _summary(args: argparse.Namespace) -> int:
    print(registry.summary(args.evaluation), end="")
    return 0


def register(commands: Any) -> None:
    """Add `snapshot` and the `pipeline` group to the `gridcast` parser."""
    parser = commands.add_parser("snapshot", help="write the training history snapshot")
    parser.add_argument("--out", type=Path, required=True, help="Parquet file to write")
    parser.add_argument(
        "--source", type=Path, help="ods001 export to normalise instead of the database"
    )
    parser.add_argument(
        "--weather", type=Path, help="weather history to add (`gridcast weather-history`)"
    )
    parser.set_defaults(handler=_snapshot)

    group = commands.add_parser("pipeline", help="Azure ML training pipeline")
    actions = group.add_subparsers(dest="action", required=True)
    # The value ends up in the Azure ML job's shell command, so only known names pass.
    features = {"choices": sorted(FEATURE_SETS), "default": "v1", "help": "feature set"}

    step = actions.add_parser("backtest", help="step 1: backtest and log scores")
    step.add_argument("--history", type=Path, required=True)
    step.add_argument("--features", **features)
    step.add_argument("--out", type=Path, required=True)
    step.set_defaults(handler=_backtest)

    step = actions.add_parser("gate", help="step 2: promotion gate against the champion")
    step.add_argument("--candidate", type=Path, required=True, help="backtest output")
    step.add_argument("--history", type=Path, required=True, help="same history as the backtest")
    step.add_argument("--champion", type=Path, help="registered champion model folder")
    step.add_argument("--out", type=Path, required=True)
    step.set_defaults(handler=_gate)

    step = actions.add_parser("train", help="step 3: final model if the gate passed")
    step.add_argument("--history", type=Path, required=True)
    step.add_argument("--evaluation", type=Path, required=True, help="gate output")
    step.add_argument("--out", type=Path, required=True)
    step.set_defaults(handler=_train)

    tag = {"action": "append", "default": [], "metavar": "KEY=VALUE"}

    spec = actions.add_parser("spec", help="write the pipeline job with pinned inputs")
    spec.add_argument("--history", required=True, help="data asset, azureml:<name>:<version>")
    spec.add_argument("--environment", required=True, help="azureml:<name>:<version>")
    spec.add_argument("--champion", help="model to compare with, azureml:<name>:<version>")
    spec.add_argument("--features", **features)
    spec.add_argument("--tag", **tag)
    spec.add_argument("--template", type=Path, default=AZUREML_DIR)
    spec.add_argument("--out", type=Path, default=Path(".data/azureml"))
    spec.set_defaults(handler=_spec)

    ref = actions.add_parser("reference", help="pick the model a candidate is compared with")
    ref.add_argument("--models", type=Path, default=Path("-"), help="`az ml model list` JSON")
    ref.set_defaults(handler=_reference)

    tags = actions.add_parser("tags", help="registry tags for a trained model, one per line")
    tags.add_argument("--evaluation", type=Path, required=True)
    tags.add_argument("--model", type=Path, required=True)
    tags.add_argument("--tag", **tag)
    tags.set_defaults(handler=_tags)

    summary = actions.add_parser("summary", help="Markdown summary of a gate decision")
    summary.add_argument("--evaluation", type=Path, required=True)
    summary.set_defaults(handler=_summary)
