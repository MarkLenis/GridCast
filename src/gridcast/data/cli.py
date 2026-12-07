"""Daily-cycle subcommands: ingest, weather, naive, evaluate, report, watchdog."""

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import Engine

from gridcast.data.baseline import NAIVE_SOURCE, NAIVE_VERSION, naive_forecast
from gridcast.data.evaluation import evaluate
from gridcast.data.ingest import ingest
from gridcast.data.monitoring import daily_report, watchdog
from gridcast.data.weather import archive_weather
from gridcast.domain.contract import ForecastRun, check_forecast
from gridcast.errors import GridcastError
from gridcast.settings import Settings, get_settings
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient
from gridcast.storage import repository
from gridcast.storage.db import make_engine
from gridcast.storage.rawstore import open_raw_store
from gridcast.storage.runs import tracked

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
        result = archive_weather(
            settings, conn, client, open_raw_store(settings.raw_store_url), started
        )
        detail.update(asdict(result))
    _emit(asdict(result))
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


def _report(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    with engine.connect() as conn:
        print(daily_report(conn, now()), end="")
    return 0


def _watchdog(_: argparse.Namespace, settings: Settings, engine: Engine) -> int:
    with engine.connect() as conn:
        checks = watchdog(settings, conn, now())
    for check in checks:
        _emit(asdict(check))
    return 0 if all(check.ok for check in checks) else 1


def register(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    commands.add_parser(
        "ingest", help="load Elia history and today's window into the database"
    ).set_defaults(handler=_guarded(_ingest))
    commands.add_parser("weather", help="archive today's Open-Meteo forecast").set_defaults(
        handler=_guarded(_weather)
    )
    naive = commands.add_parser("naive", help="issue the naive baseline forecast")
    naive.add_argument("--day", type=date.fromisoformat, help="target day, default tomorrow")
    naive.set_defaults(handler=_guarded(_naive))
    commands.add_parser("evaluate", help="score past days against measured load").set_defaults(
        handler=_guarded(_evaluate)
    )
    commands.add_parser("report", help="print the daily summary as Markdown").set_defaults(
        handler=_guarded(_report)
    )
    commands.add_parser(
        "watchdog", help="check that today's cycle produced its outputs"
    ).set_defaults(handler=_guarded(_watchdog))
