"""`gridcast serve` runs the API with uvicorn; `gridcast smoke` checks a running one."""

import argparse
import json
import logging
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI

from gridcast.api import smoke
from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.api.export import export
from gridcast.api.serving_model import load_serving_model
from gridcast.api.store import SqlStore, make_api_engine
from gridcast.settings import Settings, get_settings
from gridcast.sources.energy_charts import EnergyChartsClient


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


def http_client(settings: Settings) -> httpx.Client:
    return httpx.Client(timeout=settings.http_timeout_seconds)


def _site_export(args: argparse.Namespace) -> int:
    settings = get_settings()
    if args.model is not None:
        settings = settings.model_copy(update={"model_dir": args.model})
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    engine = make_api_engine(settings)
    try:
        with http_client(settings) as client:
            prices = EnergyChartsClient(client, str(settings.energy_charts_url))
            service = ForecastService(SqlStore(engine), load_serving_model(settings), settings)
            meta = export(service, settings, args.out, partial(prices.prices, settings.price_zone))
    finally:
        engine.dispose()
    print(json.dumps(meta))
    return 0


def openapi_document() -> dict[str, Any]:
    """The API's OpenAPI schema; building it touches no database."""
    settings = Settings(_env_file=None)
    service = ForecastService(SqlStore(make_api_engine(settings)), None, settings)
    schema: dict[str, Any] = create_app(service, settings).openapi()
    return schema


def _openapi(args: argparse.Namespace) -> int:
    document = json.dumps(openapi_document(), indent=2) + "\n"
    if args.out is None:
        print(document, end="")
    else:
        args.out.write_text(document)
    return 0


def register(commands: Any) -> None:
    parser = commands.add_parser("serve", help="run the forecast API")
    parser.add_argument("--host", help="default GRIDCAST_API_HOST")
    parser.add_argument("--port", type=int, help="default GRIDCAST_API_PORT")
    parser.set_defaults(handler=_serve)

    site = commands.add_parser("site-export", help="write the site's snapshot JSON")
    site.add_argument("--out", type=Path, required=True, help="folder, e.g. web/public/data")
    site.add_argument("--model", type=Path, help="model folder, default GRIDCAST_MODEL_DIR")
    site.set_defaults(handler=_site_export)

    openapi = commands.add_parser("openapi", help="print the API's OpenAPI schema")
    openapi.add_argument("--out", type=Path, help="write to this file instead")
    openapi.set_defaults(handler=_openapi)

    smoke.register(commands)
