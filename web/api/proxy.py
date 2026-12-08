"""Read-only proxy from the site's /api/* to the GridCast API on AKS.

The API key stays here, in the Static Web App's settings; browsers never see it. While the
cluster is off (GRIDCAST_API_URL empty or unreachable) every request answers 503 and the
site falls back to its static snapshot.
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

TIMEOUT_SECONDS = 8.0
# Only the API's read-only routes: health checks and /v1/*.
ALLOWED = re.compile(r"^(healthz|readyz|v1(/[A-Za-z0-9_.\-]+)*)$")
PASSED_HEADERS = ("content-type", "cache-control", "retry-after", "etag", "last-modified")


@dataclass
class Answer:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)


def _problem(status: int, detail: str) -> Answer:
    body = json.dumps({"detail": detail}).encode()
    return Answer(status, body, {"content-type": "application/json", "cache-control": "no-store"})


def upstream_url(base: str, path: str, query: str) -> str:
    return f"{base.rstrip('/')}/{path}" + (f"?{query}" if query else "")


def forward(path: str, query: str, env: dict[str, str] | None = None) -> Answer:
    """Answer GET /api/{path}?{query} from the upstream API, or 503 when it is away."""
    env = dict(os.environ) if env is None else env
    path = path.strip("/")
    if not ALLOWED.match(path) or ".." in path:
        return _problem(404, "not found")
    base = env.get("GRIDCAST_API_URL", "").strip()
    if not base:
        return _problem(503, "the API is off; the site shows its daily snapshot")
    headers = {"accept": "application/json", "user-agent": "gridcast-site-proxy"}
    if env.get("GRIDCAST_API_KEY"):
        headers["x-api-key"] = env["GRIDCAST_API_KEY"]
    request = urllib.request.Request(upstream_url(base, path, query), headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            status, body, got = response.status, response.read(), response.headers
    except urllib.error.HTTPError as exc:
        status, body, got = exc.code, exc.read(), exc.headers
    except (urllib.error.URLError, TimeoutError, OSError):
        return _problem(503, "the API did not answer; the site shows its daily snapshot")
    if status == 401:  # a wrong key is our problem, not the visitor's
        return _problem(502, "the proxy is not authorised by the API")
    kept = {k: got[k] for k in PASSED_HEADERS if got.get(k)}
    return Answer(status, body, kept)


def split_query(url: str) -> str:
    return urllib.parse.urlsplit(url).query
