"""PostgreSQL integration: migrations and idempotent writes."""

from collections.abc import Callable
from datetime import UTC, date, datetime

import pandas as pd
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, Engine, inspect
from sqlalchemy.exc import OperationalError

from gridcast import cli
from gridcast.data.frames import load_frame
from gridcast.domain.contract import ForecastRun, QuantileForecast
from gridcast.settings import get_settings
from gridcast.storage import db, repository
from gridcast.storage.models import Base
from tests.conftest import elia_records


def test_migrations_match_models(engine: Engine) -> None:
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_downgrade_and_upgrade(engine: Engine, database_url: str) -> None:
    db.downgrade(database_url, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    command.upgrade(db.alembic_config(database_url), "head")
    assert "grid_load" in inspect(engine).get_table_names()


def test_load_upsert_is_idempotent_and_keeps_values(engine: Engine) -> None:
    frame = load_frame(elia_records("ods002_2026-12-07"))
    with engine.begin() as conn:
        first = repository.upsert_load(conn, frame, "ods002")
        again = repository.upsert_load(conn, frame, "ods002")
        # A later slice without load must not erase measured values.
        repository.upsert_load(conn, frame.assign(load_mw=None), "ods001")
        latest = repository.latest_measured(conn)
        stored = repository.read_load(
            conn, frame["interval_start"].min(), datetime.max.replace(tzinfo=UTC)
        )
    assert (first.inserted, first.updated) == (672, 0)
    assert (again.inserted, again.updated) == (0, 0)
    assert latest == datetime(2026, 12, 7, 18, 45, tzinfo=UTC)
    assert stored["load_mw"].notna().sum() == 80
    assert repository.upsert_load(engine.connect(), frame.iloc[:0], "x").inserted == 0


def test_forecast_is_written_once(engine: Engine) -> None:
    run = ForecastRun(date(2026, 12, 8))
    rows = [QuantileForecast(interval_start=t, p10=1, p50=2, p90=3) for t in run.intervals]

    def write(conn: Connection, rows: list[QuantileForecast]) -> int:
        return repository.insert_forecast(
            conn,
            source="naive",
            model_version="v",
            target_day=run.target_day,
            issued_at=run.issued_at,
            data_cutoff=run.data_cutoff,
            rows=rows,
        )

    with engine.begin() as conn:
        assert write(conn, rows) == 96
        assert write(conn, [row.model_copy(update={"p50": 2.5}) for row in rows]) == 0
        assert write(conn, []) == 0
        stored = repository.read_forecasts(conn, run.target_day)
        assert repository.forecast_exists(conn, "naive", "v", run.target_day)
    assert (stored["p50"] == 2).all()
    assert isinstance(stored["interval_start"].dtype, pd.DatetimeTZDtype)


def test_empty_writes(engine: Engine) -> None:
    with engine.begin() as conn:
        repository.upsert_scores(conn, [])
        assert repository.insert_weather(conn, []) == 0
        assert repository.last_run(conn, "ingest") is None
        assert repository.latest_measured(conn) is None


def test_db_cli(engine: Engine, database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRIDCAST_DATABASE_URL", database_url)
    get_settings.cache_clear()
    try:
        assert cli.main(["db", "downgrade", "base"]) == 0
        assert inspect(engine).get_table_names() == ["alembic_version"]
        assert cli.main(["db", "upgrade"]) == 0
    finally:
        get_settings.cache_clear()
    assert "forecasts" in inspect(engine).get_table_names()


class _FlakyEngine:
    """Refuses the first `failures` connections, then connects."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.attempts = 0
        self.disposed = False

    def connect(self) -> "_FlakyEngine":
        self.attempts += 1
        if self.attempts <= self.failures:
            raise OperationalError("connect", {}, Exception("connection timeout expired"))
        return self

    def __enter__(self) -> "_FlakyEngine":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def dispose(self) -> None:
        self.disposed = True


def _fake_clock(sleeps: list[float]) -> tuple[Callable[[float], None], Callable[[], float]]:
    return sleeps.append, lambda: sum(sleeps)


def test_wait_until_reachable_retries_with_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FlakyEngine(failures=3)
    monkeypatch.setattr(db, "create_engine", lambda *_, **__: engine)
    sleeps: list[float] = []
    sleep, clock = _fake_clock(sleeps)
    db.wait_until_reachable("postgresql+psycopg://x", 600, sleep=sleep, clock=clock)
    assert engine.attempts == 4
    assert sleeps == [10, 20, 40]
    assert engine.disposed


def test_wait_until_reachable_gives_up_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FlakyEngine(failures=100)
    monkeypatch.setattr(db, "create_engine", lambda *_, **__: engine)
    sleeps: list[float] = []
    sleep, clock = _fake_clock(sleeps)
    with pytest.raises(OperationalError):
        db.wait_until_reachable("postgresql+psycopg://x", 100, sleep=sleep, clock=clock)
    assert sleeps == [10, 20, 40, 30]
    assert engine.disposed
