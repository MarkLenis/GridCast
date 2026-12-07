"""Shared JSON GET with uniform error mapping."""

from typing import Any

import httpx

from gridcast.errors import SourceUnavailableError


def get_json(client: httpx.Client, url: str, params: dict[str, Any]) -> Any:
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SourceUnavailableError(f"GET {url} failed: {exc}") from exc
