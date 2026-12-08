"""Journal of pipeline commands in `pipeline_runs`, written even when a step fails."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Engine

from gridcast.storage import repository


def trigger_from_env() -> str:
    """schedule | manual | <other GitHub event> | local."""
    event = os.environ.get("GITHUB_EVENT_NAME")
    if event is None:
        return "local"
    return {"workflow_dispatch": "manual"}.get(event, event)


def run_url_from_env() -> str | None:
    keys = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    server, repo, run_id = (os.environ.get(key) for key in keys)
    if not (server and repo and run_id):
        return None
    return f"{server}/{repo}/actions/runs/{run_id}"


def workflow_from_env() -> str | None:
    """Name of the GitHub Actions workflow running the command, if any."""
    return os.environ.get("GITHUB_WORKFLOW")


def record(
    engine: Engine,
    command: str,
    status: str,
    started_at: datetime,
    detail: dict[str, Any],
    target_day: date | None = None,
) -> None:
    """Write one run to the journal, with the workflow and trigger of this environment."""
    workflow = workflow_from_env()
    with engine.begin() as conn:
        repository.record_run(
            conn,
            command=command,
            trigger=trigger_from_env(),
            status=status,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            target_day=target_day,
            detail={**({"workflow": workflow} if workflow else {}), **detail},
            run_url=run_url_from_env(),
        )


@contextmanager
def tracked(
    engine: Engine, command: str, started_at: datetime, target_day: date | None = None
) -> Iterator[dict[str, Any]]:
    """Yield a detail dict to fill; record the run as ok or failed on exit."""
    detail: dict[str, Any] = {}
    status = "failed"
    try:
        yield detail
        status = "ok"
    except Exception as exc:
        detail["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        record(engine, command, status, started_at, detail, target_day)
