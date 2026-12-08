"""Daily-cycle subcommands: ingest, weather, naive, evaluate, report, watchdog."""

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from sqlalchemy import Engine

from gridcast.data.backtest import import_backtest
from gridcast.data.baseline import NAIVE_SOURCE, NAIVE_VERSION, naive_forecast
from gridcast.data.evaluation import evaluate
from gridcast.data.ingest import ingest
from gridcast.data.monitoring import daily_report, watchdog
from gridcast.data.weather import archive_day_ahead, archive_weather
from gridcast.data.weather_history import REANALYSIS_FROM, weather_history
from gridcast.domain.contract import ForecastRun, check_forecast
from gridcast.errors import GridcastError
from gridcast.modeling.commands import RESULTS_FILE
from gridcast.settings import Settings, get_settings
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient
from gridcast.storage import repository
from gridcast.storage.db import make_engine
from gridcast.storage.rawstore import open_raw_store
from gridcast.storage.runs import record, tracked

Handler = Callable[[argparse.Namespace], int]


def http_client(settings: Settings) -> httpx.Client:
    return httpx.Client(timeout=settings.http_timeout_seconds)


def now() -> datetime:
    return datetime.now(UTC)


def _emit(payload: Any) -> None:
    print(json.dumps(payload, default=str))


def _guarded(command: Callable[[argparse.Namespace, Settings, Engine], int]) -> Handler:
    """Expected failures end the command with exit code 1 and a one-line reason."""

    def handler(args: argparse.Namespace) -> int:
        settings = get_settings()
        engine = make_engine(settings)
        try:
            return command(args, settings, engine)
        except GridcastError as exc:
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        finally:
            engine.dispose()

    return handler


def _ingest(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    started = now()
    with (
        tracked(engine, "ingest", started) as detail,
        engine.connect() as conn,
        http_client(settings) as http,
    ):
        elia = EliaClient(http, str(settings.elia_base_url))
        results = ingest(settings, conn, elia, open_raw_store(settings.raw_store_url), started)
        detail["slices"] = [asdict(result) for result in results]
    for result in results:
        _emit(asdict(result))
    return 0


def _weather(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    started = now()
    with (
        tracked(engine, "weather", started) as detail,
        engine.connect() as conn,
        http_client(settings) as http,
    ):
        client = OpenMeteoClient(http, settings.weather_latitude, settings.weather_longitude)
        store = open_raw_store(settings.raw_store_url)
        result = archive_weather(settings, conn, client, store, started)
        day_ahead = archive_day_ahead(settings, conn, http, store, started)
        detail.update(asdict(result), day_ahead=asdict(day_ahead))
    _emit(asdict(result))
    _emit(asdict(day_ahead))
    return 0


def _weather_history(args: argparse.Namespace) -> int:
    settings = get_settings()
    today = now().date()
    try:
        with http_client(settings) as http:
            frame = weather_history(
                http,
                str(settings.open_meteo_previous_runs_url),
                str(settings.open_meteo_archive_url),
                args.start,
                args.end or today + timedelta(days=1),
                args.cache,
                today,
            )
    except GridcastError as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(args.out)
    _emit(
        {
            "out": str(args.out),
            "hours": len(frame),
            "first": frame.index.min(),
            "last": frame.index.max(),
        }
    )
    return 0


def _naive(args: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    started = now()
    run = ForecastRun(args.day) if args.day else ForecastRun.issued_on(started)
    with tracked(engine, "naive", started, run.target_day) as detail, engine.connect() as conn:
        if repository.forecast_exists(conn, NAIVE_SOURCE, NAIVE_VERSION, run.target_day):
            detail["skipped"] = True
            _emit({"target_day": run.target_day, "skipped": True})
            return 0
        # Two weekly lags of the band window, plus the fallback lag of the target day.
        span = timedelta(days=settings.naive_band_days + 15)
        load = repository.read_load(conn, run.data_cutoff - span, run.data_cutoff)["load_mw"]
        rows = naive_forecast(run, load, settings.naive_band_days)
        check_forecast(run, rows)
        written = repository.insert_forecast(
            conn,
            source=NAIVE_SOURCE,
            model_version=NAIVE_VERSION,
            target_day=run.target_day,
            issued_at=started,
            data_cutoff=run.data_cutoff,
            rows=rows,
        )
        conn.commit()
        detail.update(intervals=written)
    _emit({"target_day": run.target_day, "intervals": written, "skipped": False})
    return 0


def _evaluate(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    started = now()
    with tracked(engine, "evaluate", started) as detail, engine.connect() as conn:
        rows = evaluate(conn, started)
        detail["scores"] = len(rows)
    for row in rows:
        _emit(row)
    return 0


def _backtest_import(args: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    started = now()
    path: Path = args.results
    results = pd.read_parquet(path / RESULTS_FILE if path.is_dir() else path)
    with tracked(engine, "backtest-import", started) as detail, engine.connect() as conn:
        days = import_backtest(conn, results, args.model_version, started)
        conn.commit()
        detail.update(model_version=args.model_version, days=len(days))
    _emit(
        {
            "model_version": args.model_version,
            "days": len(days),
            "first": min(days, default=None),
            "last": max(days, default=None),
        }
    )
    return 0


def _report(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    with engine.connect() as conn:
        print(daily_report(conn, now()), end="")
    return 0


def _watchdog(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    started = now()
    with engine.connect() as conn:
        checks = watchdog(settings, conn, started)
    ok = all(check.ok for check in checks)
    failed = [check.name for check in checks if not check.ok]
    record(engine, "watchdog", "ok" if ok else "failed", started, {"failed": failed})
    for check in checks:
        _emit(asdict(check))
    return 0 if ok else 1


def register(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    commands.add_parser(
        "ingest", help="load Elia history and today's window into the database"
    ).set_defaults(handler=_guarded(_ingest))
    commands.add_parser(
        "weather", help="archive today's Open-Meteo forecast and day-ahead weather"
    ).set_defaults(handler=_guarded(_weather))
    history = commands.add_parser(
        "weather-history", help="download day-ahead weather history for training"
    )
    history.add_argument("--out", type=Path, default=Path("data/weather.parquet"))
    history.add_argument("--cache", type=Path, default=Path(".data/open-meteo"))
    history.add_argument("--start", type=date.fromisoformat, default=REANALYSIS_FROM)
    history.add_argument("--end", type=date.fromisoformat, help="default tomorrow")
    history.set_defaults(handler=_weather_history)
    naive = commands.add_parser("naive", help="issue the naive baseline forecast")
    naive.add_argument("--day", type=date.fromisoformat, help="target day, default tomorrow")
    naive.set_defaults(handler=_guarded(_naive))
    commands.add_parser("evaluate", help="score past days against measured load").set_defaults(
        handler=_guarded(_evaluate)
    )
    imported = commands.add_parser(
        "backtest-import", help="store backtest forecasts as source `backtest` for the site"
    )
    imported.add_argument(
        "--results", type=Path, required=True, help="backtest folder or its results.parquet"
    )
    imported.add_argument("--model-version", required=True, help="version label, e.g. v2")
    imported.set_defaults(handler=_guarded(_backtest_import))
    commands.add_parser("report", help="print the daily summary as Markdown").set_defaults(
        handler=_guarded(_report)
    )
    commands.add_parser(
        "watchdog", help="check that today's cycle produced its outputs"
    ).set_defaults(handler=_guarded(_watchdog))
