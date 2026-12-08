"""The site's /api proxy (web/api/proxy.py) against a local stand-in for the API."""

import importlib.util
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import ModuleType
from typing import ClassVar

import pytest

PROXY = Path(__file__).resolve().parents[1] / "web" / "api" / "proxy.py"


def load_proxy() -> ModuleType:
    spec = importlib.util.spec_from_file_location("site_proxy", PROXY)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


proxy = load_proxy()


class Upstream(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, str | None]]] = []

    def do_GET(self) -> None:
        Upstream.seen.append((self.path, self.headers.get("x-api-key")))
        if self.headers.get("x-api-key") != "secret":
            self.send_response(401)
            self.end_headers()
            return
        body = json.dumps({"path": self.path}).encode()
        self.send_response(200 if not self.path.startswith("/v1/missing") else 404)
        self.send_header("content-type", "application/json")
        self.send_header("x-internal", "do not pass")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def upstream() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    Upstream.seen.clear()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


def test_forwards_reads_with_the_key(upstream: str) -> None:
    env = {"GRIDCAST_API_URL": upstream, "GRIDCAST_API_KEY": "secret"}
    answer = proxy.forward("v1/history", "days=7&resolution=15min", env)
    assert answer.status == 200
    assert json.loads(answer.body) == {"path": "/v1/history?days=7&resolution=15min"}
    assert answer.headers == {"content-type": "application/json"}  # internal headers dropped
    assert Upstream.seen == [("/v1/history?days=7&resolution=15min", "secret")]
    assert proxy.forward("v1/missing", "", env).status == 404  # API errors pass through


def test_off_unreachable_or_misconfigured(upstream: str) -> None:
    assert proxy.forward("healthz", "", {}).status == 503  # cluster off
    gone = {"GRIDCAST_API_URL": "http://127.0.0.1:9", "GRIDCAST_API_KEY": "secret"}
    assert proxy.forward("healthz", "", gone).status == 503
    wrong = {"GRIDCAST_API_URL": upstream, "GRIDCAST_API_KEY": "wrong"}
    assert proxy.forward("v1/status", "", wrong).status == 502


@pytest.mark.parametrize("path", ["", "docs", "openapi.json", "v1/../admin", "metrics"])
def test_only_read_routes(upstream: str, path: str) -> None:
    env = {"GRIDCAST_API_URL": upstream, "GRIDCAST_API_KEY": "secret"}
    assert proxy.forward(path, "", env).status == 404
    assert Upstream.seen == []
