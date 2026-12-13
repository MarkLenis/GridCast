"""Shared JSON GET with retries and uniform error mapping."""

import time
from typing import Any

import httpx

from gridcast.errors import SourceUnavailableError

ATTEMPTS = 3
BACKOFF_SECONDS = 2.0
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def get_json(
    client: httpx.Client,
    url: str,
    params: dict[str, Any],
    empty_statuses: frozenset[int] = frozenset(),
) -> Any:
    """GET and decode JSON, retrying transient failures with growing pauses.
    A status in `empty_statuses` means "no data" to this source and gives None."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = client.get(url, params=params)
            if response.status_code in empty_statuses:
                return None
            if response.status_code in RETRY_STATUSES and attempt < ATTEMPTS:
                _sleep(BACKOFF_SECONDS * 2 ** (attempt - 1))
                continue
            response.raise_for_status()
            return response.json()
        except httpx.TransportError as exc:
            if attempt == ATTEMPTS:
                raise SourceUnavailableError(f"GET {url} failed: {exc}") from exc
            _sleep(BACKOFF_SECONDS * 2 ** (attempt - 1))
        except (httpx.HTTPError, ValueError) as exc:
            raise SourceUnavailableError(f"GET {url} failed: {exc}") from exc
    raise AssertionError("unreachable")  # pragma: no cover
