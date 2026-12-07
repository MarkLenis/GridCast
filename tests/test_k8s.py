"""The manifests and the code agree: probes, settings, Services the canary analysis needs."""

from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import yaml

from gridcast.api.app import create_app
from gridcast.api.chain import ForecastService
from gridcast.cli import build_parser
from gridcast.settings import Settings
from tests.api_support import MemoryStore

K8S = Path(__file__).parents[1] / "k8s"


def manifests() -> dict[tuple[str, str], dict[str, Any]]:
    found = {}
    for path in K8S.glob("*.yaml"):
        for document in yaml.safe_load_all(path.read_text()):
            if document and "kind" in document and "metadata" in document:
                found[document["kind"], document["metadata"]["name"]] = document
    return found


@pytest.fixture(scope="module")
def objects() -> dict[tuple[str, str], dict[str, Any]]:
    return manifests()


def pod_specs(objects: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    rollout = objects["Rollout", "gridcast-api"]["spec"]["template"]["spec"]
    analysis = objects["AnalysisTemplate", "gridcast-smoke"]["spec"]["metrics"][0]
    return [rollout, analysis["provider"]["job"]["spec"]["template"]["spec"]]


def test_probes_hit_existing_routes(objects: dict[tuple[str, str], dict[str, Any]]) -> None:
    settings = Settings()
    app = create_app(ForecastService(MemoryStore(pd.DataFrame()), None, settings), settings)
    routes = {getattr(route, "path", None) for route in app.routes}
    (container,) = pod_specs(objects)[0]["containers"]
    for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
        assert container[probe]["httpGet"]["path"] in routes


def test_environment_matches_settings(objects: dict[tuple[str, str], dict[str, Any]]) -> None:
    fields = set(Settings.model_fields)
    for spec in pod_specs(objects):
        # Service links would inject GRIDCAST_API_PORT=tcp://... and break the settings.
        assert spec["enableServiceLinks"] is False
        for container in spec["containers"]:
            for variable in container["env"]:
                name = variable["name"]
                assert name.startswith("GRIDCAST_")
                assert name.removeprefix("GRIDCAST_").lower() in fields


def test_analysis_reaches_canary_and_stable(
    objects: dict[tuple[str, str], dict[str, Any]],
) -> None:
    canary = objects["Rollout", "gridcast-api"]["spec"]["strategy"]["canary"]
    (container,) = pod_specs(objects)[1]["containers"]
    command, url, flag, baseline = container["args"]
    assert (command, flag) == ("smoke", "--baseline")
    assert url == f"http://{canary['canaryService']}"
    assert baseline == f"http://{canary['stableService']}"
    for name in (canary["canaryService"], canary["stableService"], "gridcast-api"):
        assert ("Service", name) in objects
    build_parser().parse_args(container["args"])  # the CLI accepts them


def test_port_names_line_up(objects: dict[tuple[str, str], dict[str, Any]]) -> None:
    (container,) = pod_specs(objects)[0]["containers"]
    ports = {port["name"]: port["containerPort"] for port in container["ports"]}
    assert ports == {"http": Settings().api_port}
    for (kind, _), document in objects.items():
        if kind == "Service":
            assert {p["targetPort"] for p in document["spec"]["ports"]} <= set(ports)
