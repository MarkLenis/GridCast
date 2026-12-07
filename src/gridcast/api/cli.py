"""`gridcast serve` runs the API with uvicorn; `gridcast smoke` checks a running one."""

import argparse
import logging
from typing import Any

import uvicorn
from fastapi import FastAPI

from gridcast.api import smoke
from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.api.serving_model import load_serving_model
from gridcast.api.store import SqlStore, make_api_engine
from gridcast.settings import Settings, get_settings


def build_app(settings: Settings) -> FastAPI:
    service = ForecastService(
        SqlStore(make_api_engine(settings)), load_serving_model(settings), settings
    )
    return create_app(service, settings)


def _serve(args: argparse.Namespace) -> int:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    uvicorn.run(
        build_app(settings),
        host=args.host or settings.api_host,
        port=args.port or settings.api_port,
        log_config=None,
    )
    return 0


def register(commands: Any) -> None:
    parser = commands.add_parser("serve", help="run the forecast API")
    parser.add_argument("--host", help="default GRIDCAST_API_HOST")
    parser.add_argument("--port", type=int, help="default GRIDCAST_API_PORT")
    parser.set_defaults(handler=_serve)
    smoke.register(commands)
