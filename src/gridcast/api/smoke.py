"""`gridcast smoke`: check a running API the way a client sees it.

The canary analysis job runs it against the canary Service and compares with the
stable one; the deploy workflow runs it against the public address after a rollout.
Each check is one JSON line; the exit code is 1 if any check failed.
"""

import argparse
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from gridcast.api.schemas import ChargingWindowsOut, ForecastOut
from gridcast.domain.contract import day_intervals, local_day_bounds
from gridcast.modeling.model import METADATA_FILE
from gridcast.settings import Settings, get_settings

MODEL_SOURCE = "model"
# Fields of model.json that identify the trained model; /v1/model returns them too.
IDENTITY_FIELDS = ("history_sha256", "trained_through", "margin", "config")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class Expected:
    """What the checked API must serve: its model version and the model's identity."""

    version: str | None = None
    model: Mapping[str, Any] | None = None
    require_model: bool = False


def local_model(directory: Path | None) -> dict[str, Any] | None:
    """Identity fields of the model in `directory`, or None without one."""
    if directory is None or not (directory / METADATA_FILE).is_file():
        return None
    document = json.loads((directory / METADATA_FILE).read_text())
    return {key: document[key] for key in IDENTITY_FIELDS if key in document}


def _get(client: httpx.Client, path: str) -> httpx.Response | str:
    """The response, or why there is none."""
    try:
        return client.get(path)
    except httpx.HTTPError as exc:
        return f"{type(exc).__name__}: {exc}"


def _status(name: str, client: httpx.Client, path: str) -> Check:
    response = _get(client, path)
    if isinstance(response, str):
        return Check(name, False, response)
    return Check(name, response.status_code == 200, f"{path} {response.status_code}")


def _model(client: httpx.Client, expected: Expected) -> Check:
    response = _get(client, "/v1/model")
    if isinstance(response, str) or response.status_code != 200:
        code = response if isinstance(response, str) else response.status_code
        return Check("model", False, f"/v1/model {code}")
    body = response.json()
    problems = []
    if expected.version is not None and body["version"] != expected.version:
        problems.append(f"version {body['version']}, expected {expected.version}")
    for key, value in (expected.model or {}).items():
        if body["metadata"].get(key) != value:
            problems.append(f"{key} differs from the model in this image")
    detail = "; ".join(problems) or f"version {body['version']}"
    return Check("model", not problems, detail)


def forecast_problems(forecast: ForecastOut) -> list[str]:
    """Contract checks on a served forecast: every interval of the day, ordered quantiles."""
    problems = []
    expected = day_intervals(forecast.target_day)
    starts = tuple(row.interval_start for row in forecast.intervals)
    if starts != expected:
        problems.append(f"{len(starts)} intervals, expected {len(expected)}")
    values = [v for row in forecast.intervals for v in (row.p10, row.p50, row.p90)]
    if not all(math.isfinite(v) for v in values):
        problems.append("non-finite values")
    elif not all(row.p10 <= row.p50 <= row.p90 for row in forecast.intervals):
        problems.append("quantiles cross")
    return problems


@dataclass(frozen=True)
class Served:
    """One answer to GET /v1/forecasts/{day}: a forecast, an honest 503 or a failure."""

    forecast: ForecastOut | None = None
    unavailable: bool = False
    problem: str | None = None

    @property
    def by_model(self) -> bool:
        return (
            self.forecast is not None
            and self.forecast.source == MODEL_SOURCE
            and not self.forecast.degraded
        )

    def describe(self) -> str:
        if self.forecast is not None:
            f = self.forecast
            state = "degraded" if f.degraded else "current"
            return f"{f.source} {f.model_version} ({f.method}, {state}) for {f.target_day}"
        return "503 with Retry-After" if self.unavailable else str(self.problem)


def fetch_forecast(client: httpx.Client, day: str) -> Served:
    response = _get(client, f"/v1/forecasts/{day}")
    if isinstance(response, str):
        return Served(problem=response)
    if response.status_code == 503 and "retry-after" in response.headers:
        return Served(unavailable=True)
    if response.status_code != 200:
        return Served(problem=f"status {response.status_code}")
    try:
        forecast = ForecastOut.model_validate(response.json())
    except ValidationError as exc:
        return Served(problem=f"schema: {exc.error_count()} errors")
    problems = forecast_problems(forecast)
    return Served(forecast, problem="; ".join(problems) or None)


def _forecast(served: Served, expected: Expected) -> Check:
    ok = served.problem is None
    detail = served.describe()
    if ok and expected.require_model and not served.by_model:
        ok, detail = False, f"{detail}; the current model must serve it"
    if ok and served.by_model and expected.version is not None:
        version = served.forecast.model_version if served.forecast else None
        if version != expected.version:
            ok, detail = False, f"{detail}; expected model {expected.version}"
    return Check("forecast", ok, detail)


def _versus_baseline(served: Served, baseline: Served) -> Check:
    """The checked API must not answer worse than the baseline on the same database."""
    detail = f"baseline: {baseline.describe()}"
    if baseline.forecast is None:
        return Check("forecast vs baseline", True, detail)
    if served.forecast is None:
        return Check("forecast vs baseline", False, f"no forecast; {detail}")
    if baseline.by_model and not served.by_model:
        return Check("forecast vs baseline", False, f"not served by its model; {detail}")
    return Check("forecast vs baseline", True, detail)


def _windows(client: httpx.Client, day: str) -> Check:
    response = _get(client, f"/v1/charging-windows/{day}?hours=3")
    if isinstance(response, str) or response.status_code != 200:
        code = response if isinstance(response, str) else response.status_code
        return Check("charging windows", False, f"status {code}")
    windows = ChargingWindowsOut.model_validate(response.json())
    start, end = local_day_bounds(windows.target_day)
    found = [*windows.best, *windows.peak]
    inside = all(start <= w.start < w.end <= end for w in found)
    ok = bool(windows.best) and bool(windows.peak) and inside
    return Check("charging windows", ok, f"{len(windows.best)} best, {len(windows.peak)} peak")


def run_checks(
    client: httpx.Client,
    expected: Expected,
    *,
    baseline: httpx.Client | None = None,
    day: str = "tomorrow",
) -> list[Check]:
    checks = [
        _status("alive", client, "/healthz"),
        _status("ready", client, "/readyz"),
        _model(client, expected),
    ]
    served = fetch_forecast(client, day)
    checks.append(_forecast(served, expected))
    if baseline is not None:
        checks.append(_versus_baseline(served, fetch_forecast(baseline, day)))
    if served.forecast is not None:
        checks.append(_windows(client, day))
    return checks


ClientFactory = Callable[[str], httpx.Client]


def _client_factory(settings: Settings) -> ClientFactory:
    headers = {}
    if settings.api_key is not None:
        headers["X-API-Key"] = settings.api_key.get_secret_value()

    def make(url: str) -> httpx.Client:
        return httpx.Client(base_url=url, headers=headers, timeout=settings.http_timeout_seconds)

    return make


def smoke(args: argparse.Namespace, make_client: ClientFactory | None = None) -> int:
    settings = get_settings()
    make = make_client or _client_factory(settings)
    expected = Expected(
        version=args.expect_version or settings.model_version,
        model=local_model(args.model_dir or settings.model_dir),
        require_model=args.require_model,
    )
    with make(args.url) as client:
        if args.baseline:
            with make(args.baseline) as baseline:
                checks = run_checks(client, expected, baseline=baseline, day=args.day)
        else:
            checks = run_checks(client, expected, day=args.day)
    for check in checks:
        print(json.dumps(asdict(check)))
    return 0 if all(check.ok for check in checks) else 1


def register(commands: Any) -> None:
    parser = commands.add_parser("smoke", help="check a running API as a client")
    parser.add_argument("url", help="API base URL, e.g. http://gridcast-api-canary")
    parser.add_argument("--baseline", help="API that must not answer better, e.g. the stable one")
    parser.add_argument("--day", default="tomorrow", help="forecast day, default tomorrow")
    parser.add_argument(
        "--expect-version", help="served model version, default GRIDCAST_MODEL_VERSION"
    )
    parser.add_argument(
        "--model-dir", type=Path, help="model the API must serve, default GRIDCAST_MODEL_DIR"
    )
    parser.add_argument(
        "--require-model",
        action="store_true",
        help="fail unless the current model serves the forecast (not a fallback)",
    )
    parser.set_defaults(handler=smoke)
