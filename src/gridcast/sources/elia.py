"""Elia Open Data (Opendatasoft Explore API v2.1).

ods001 holds history since 2015 (load field `totalload`); ods002 holds the
near-real-time window from local midnight today onwards (load field `measured`).
Both carry day-ahead and week-ahead forecasts with P10/P90 bands.
"""

from datetime import datetime
from typing import Any

import httpx

from gridcast.errors import SourceUnavailableError
from gridcast.sources.http import get_json


class EliaClient:
    def __init__(self, client: httpx.Client, base_url: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")

    def records(
        self,
        dataset: str,
        *,
        where: str | None = None,
        select: str | None = None,
        order_by: str = "datetime",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"order_by": order_by, "limit": limit}
        if where:
            params["where"] = where
        if select:
            params["select"] = select
        body = get_json(self._client, f"{self._base_url}/{dataset}/records", params)
        if not isinstance(body, dict) or not isinstance(body.get("results"), list):
            raise SourceUnavailableError(f"unexpected Elia response for {dataset}")
        results: list[dict[str, Any]] = body["results"]
        return results

    def export(self, dataset: str, *, where: str | None = None) -> list[dict[str, Any]]:
        """All records matching `where`, ordered by time, without the 100-row page limit."""
        params: dict[str, Any] = {"order_by": "datetime"}
        if where:
            params["where"] = where
        body = get_json(self._client, f"{self._base_url}/{dataset}/exports/json", params)
        if not isinstance(body, list):
            raise SourceUnavailableError(f"unexpected Elia export for {dataset}")
        return body

    def latest(self, dataset: str, field: str) -> datetime | None:
        """Start of the latest interval where `field` is not null."""
        rows = self.records(
            dataset,
            where=f"{field} is not null",
            select="datetime",
            order_by="datetime desc",
            limit=1,
        )
        return datetime.fromisoformat(rows[0]["datetime"]) if rows else None
