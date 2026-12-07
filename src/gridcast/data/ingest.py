"""Elia ingestion: fetch, keep the raw response, validate, upsert.

ods001 holds history and is refreshed in a daily batch (around 09:50 UTC); ods002
holds the current local day, measured with about 45 minutes of lag, plus Elia's
forecasts for the next week, and drops the day at local midnight. ods001 is read
up to today's local midnight (the last days again, or everything since
`history_start` into an empty database, in chunks); ods002 covers today onwards.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import Connection

from gridcast.data.frames import load_frame
from gridcast.data.validation import complete_days, validate_load
from gridcast.domain.contract import TIMEZONE, local_date
from gridcast.settings import Settings
from gridcast.sources.elia import EliaClient
from gridcast.storage import repository
from gridcast.storage.rawstore import RawStore, raw_key


@dataclass(frozen=True)
class IngestResult:
    dataset: str
    start: str
    end: str
    rows: int
    inserted: int
    updated: int
    complete_days: int
    raw_uri: str


def _where(start: datetime, end: datetime) -> str:
    return f"datetime >= '{start.isoformat()}' and datetime < '{end.isoformat()}'"


def history_windows(
    settings: Settings, latest: datetime | None, now: datetime
) -> list[tuple[datetime, datetime]]:
    """ods001 windows to read: a few recent days, or all missing history in chunks."""
    today = local_date(now)
    first = settings.history_start
    if latest is not None:
        first = min(today - timedelta(days=settings.ingest_lookback_days), local_date(latest))
    start = datetime.combine(first, time.min, TIMEZONE).astimezone(UTC)
    end = datetime.combine(today, time.min, TIMEZONE).astimezone(UTC)
    step = timedelta(days=settings.ingest_chunk_days)
    windows = []
    while start < end:
        windows.append((start, min(start + step, end)))
        start += step
    return windows


def _ingest_slice(
    settings: Settings,
    conn: Connection,
    store: RawStore,
    dataset: str,
    records: list[dict[str, object]],
    fetched_at: datetime,
    label: tuple[str, str],
) -> IngestResult:
    part = label[0][:10].replace("-", "")
    raw_uri = store.put(raw_key(f"elia/{dataset}", fetched_at, part), json.dumps(records).encode())
    frame = validate_load(load_frame(records), settings)
    counts = repository.upsert_load(conn, frame, dataset)
    return IngestResult(
        dataset=dataset,
        start=label[0],
        end=label[1],
        rows=len(frame),
        inserted=counts.inserted,
        updated=counts.updated,
        complete_days=len(complete_days(frame)),
        raw_uri=raw_uri,
    )


def ingest(
    settings: Settings,
    conn: Connection,
    elia: EliaClient,
    store: RawStore,
    now: datetime,
) -> list[IngestResult]:
    """Ingest missing and recent ods001 history, then today's ods002 window.

    A slice that fails validation raises DataValidationError: its raw response
    stays in the store and nothing from it reaches the database.
    """
    results = []
    history = settings.elia_history_dataset
    for start, end in history_windows(settings, repository.latest_measured(conn), now):
        records = elia.export(history, where=_where(start, end))
        label = (start.isoformat(), end.isoformat())
        results.append(_ingest_slice(settings, conn, store, history, records, now, label))
        conn.commit()
    recent = settings.elia_recent_dataset
    records = elia.export(recent)
    if not records:  # briefly empty around local midnight; ods001 covers the rest
        return results
    label = (str(records[0]["datetime"]), str(records[-1]["datetime"]))
    results.append(_ingest_slice(settings, conn, store, recent, records, now, label))
    conn.commit()
    return results
