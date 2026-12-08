"""CLI subcommands: `gridcast backtest | train | gate`."""

import argparse
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from gridcast import __version__
from gridcast.data.weather_history import read_weather
from gridcast.domain.features import FEATURE_SETS, WEATHER_SETS
from gridcast.domain.metrics import MODEL, daily_mae, monthly_scores, score_slices
from gridcast.errors import InsufficientDataError
from gridcast.modeling.gate import GateRules, evaluate_gate
from gridcast.modeling.history import (
    LOAD,
    file_digest,
    history_weather,
    last_complete_day,
    read_history,
)
from gridcast.modeling.model import TrainConfig
from gridcast.modeling.training import backtest, train
from gridcast.settings import Settings, get_settings

RESULTS_FILE = "results.parquet"
SCORES_FILE = "scores.json"
GATE_FILE = "gate.json"


def _config(settings: Settings, args: argparse.Namespace) -> TrainConfig:
    return TrainConfig(feature_set=args.features, seed=settings.model_seed)


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.write_text(json.dumps(document, indent=2, default=str) + "\n")


def _inputs(
    args: argparse.Namespace, settings: Settings
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """History and the weather it carries or `--weather` adds; weather sets need weather."""
    path: Path = args.history or settings.history_path
    weather_path: Path | None = args.weather or settings.weather_path
    history = read_history(path, read_weather(weather_path) if weather_path else None)
    weather = history_weather(history)
    if weather is None and args.features in WEATHER_SETS:
        raise InsufficientDataError(
            f"feature set {args.features} needs weather: a snapshot with weather or --weather"
        )
    return history, weather


def _backtest(args: argparse.Namespace) -> int:
    settings = get_settings()
    history, weather = _inputs(args, settings)
    end = args.end or last_complete_day(history[LOAD])
    weeks = args.weeks or settings.backtest_weeks
    retrain_every = args.retrain_every or settings.backtest_retrain_weeks
    config = _config(settings, args)
    results = backtest(
        history,
        end=end,
        weeks=weeks,
        years=settings.train_years,
        config=config,
        retrain_every=retrain_every,
        workers=args.workers or settings.backtest_workers,
        weather=weather,
    )
    scores = score_slices(results)
    monthly = monthly_scores(results)
    args.out.mkdir(parents=True, exist_ok=True)
    results.to_parquet(args.out / RESULTS_FILE)
    daily = daily_mae(results)
    _write_json(
        args.out / SCORES_FILE,
        {
            "feature_set": args.features,
            "config": asdict(config),
            "end": end,
            "weeks": weeks,
            "retrain_every": retrain_every,
            "slices": scores.to_dict(orient="index"),
            "monthly": monthly.to_dict(orient="index"),
            "daily": daily.set_axis(daily.index.map(str)).to_dict(orient="index"),
        },
    )
    print(scores.round(3).to_string())
    print(monthly[[f"mae_{MODEL}", "skill_naive", f"coverage_{MODEL}"]].round(3).to_string())
    return 0


def _train(args: argparse.Namespace) -> int:
    settings = get_settings()
    path: Path = args.history or settings.history_path
    history, weather = _inputs(args, settings)
    last_day = last_complete_day(history[LOAD])
    model = train(history[LOAD], last_day, settings.train_years, _config(settings, args), weather)
    model.metadata.update(history_sha256=file_digest(path), gridcast_version=__version__)
    model.save(args.out)
    print(json.dumps({"out": str(args.out), "margin": model.margin, **model.metadata}, default=str))
    return 0


def _gate(args: argparse.Namespace) -> int:
    settings = get_settings()
    rules = GateRules(
        mae_tolerance=settings.gate_mae_tolerance,
        coverage_min=settings.gate_coverage_min,
        coverage_max=settings.gate_coverage_max,
        min_common_days=settings.gate_min_common_days,
    )
    candidate = pd.read_parquet(args.candidate / RESULTS_FILE)
    champion = None
    if args.champion is not None:
        champion = daily_mae(pd.read_parquet(args.champion / RESULTS_FILE))[MODEL]
    decision = evaluate_gate(candidate, rules, champion)
    for check in decision.checks:
        print(json.dumps(asdict(check)))
    _write_json(
        args.candidate / GATE_FILE,
        {"passed": decision.passed, "checks": [asdict(c) for c in decision.checks]},
    )
    return 0 if decision.passed else 1


def register(commands: Any) -> None:
    """Add the modeling subcommands to the `gridcast` parser."""
    features = {"choices": sorted(FEATURE_SETS), "default": "v1", "help": "feature set"}
    history = {"type": Path, "help": "ods001 export or snapshot (Parquet or CSV)"}
    weather = {"type": Path, "help": "weather history (`gridcast weather-history`)"}

    parser = commands.add_parser("backtest", help="rolling-origin backtest over recent weeks")
    parser.add_argument("--history", **history)
    parser.add_argument("--weather", **weather)
    parser.add_argument("--features", **features)
    parser.add_argument("--weeks", type=int, help="weeks to backtest")
    parser.add_argument("--end", type=date.fromisoformat, help="last target day")
    parser.add_argument("--retrain-every", type=int, help="weeks between retrainings")
    parser.add_argument("--workers", type=int, help="parallel training processes")
    parser.add_argument("--out", type=Path, default=Path("models/backtest"))
    parser.set_defaults(handler=_backtest)

    parser = commands.add_parser("train", help="train the final model on all history")
    parser.add_argument("--history", **history)
    parser.add_argument("--weather", **weather)
    parser.add_argument("--features", **features)
    parser.add_argument("--out", type=Path, default=Path("models/candidate"))
    parser.set_defaults(handler=_train)

    parser = commands.add_parser("gate", help="check a backtest against the promotion rules")
    parser.add_argument("--candidate", type=Path, required=True, help="candidate backtest dir")
    parser.add_argument("--champion", type=Path, help="champion backtest dir")
    parser.set_defaults(handler=_gate)
