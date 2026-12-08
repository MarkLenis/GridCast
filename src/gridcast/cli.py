"""Command-line entry point: `gridcast <command>`.

Every pipeline step (ingest, forecast, evaluate, train, gate, promote, serve)
is added here as a subcommand so that CI, Azure ML jobs and pods run the same code.
"""

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime

import httpx

from gridcast import __version__
from gridcast.api import cli as api_cli
from gridcast.data import cli as data_cli
from gridcast.modeling import commands as modeling_commands
from gridcast.pipeline import cli as pipeline_cli
from gridcast.pipeline import journal
from gridcast.probe import run_probe
from gridcast.settings import get_settings
from gridcast.sources.elia import EliaClient
from gridcast.sources.open_meteo import OpenMeteoClient
from gridcast.storage import cli as storage_cli


def _probe(_: argparse.Namespace) -> int:
    settings = get_settings()
    with httpx.Client(timeout=settings.http_timeout_seconds) as client:
        checks = run_probe(
            settings,
            EliaClient(client, str(settings.elia_base_url)),
            OpenMeteoClient(client, settings.weather_latitude, settings.weather_longitude),
            datetime.now(UTC),
        )
    for check in checks:
        print(json.dumps(asdict(check)))
    return 0 if all(check.ok for check in checks) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gridcast")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "probe", help="check that data sources are reachable and fresh"
    ).set_defaults(handler=_probe)
    modeling_commands.register(commands)
    storage_cli.register(commands)
    data_cli.register(commands)
    api_cli.register(commands)
    pipeline_cli.register(commands)
    journal.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.handler(args)
    return code
