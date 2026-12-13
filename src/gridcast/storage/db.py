"""Engine creation and migrations."""

import logging
import time
from collections.abc import Callable
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import OperationalError

from gridcast.settings import Settings

MIGRATIONS = Path(__file__).with_name("migrations")
CONNECT_TIMEOUT_SECONDS = 15

log = logging.getLogger(__name__)


def make_engine(settings: Settings) -> Engine:
    return create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def upgrade(url: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(url), revision)


def downgrade(url: str, revision: str) -> None:
    command.downgrade(alembic_config(url), revision)


def wait_until_reachable(
    url: str,
    timeout_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Retry a connection until the server answers or `timeout_seconds` have passed.

    A managed server can be briefly unreachable (maintenance, restart); a daily run
    should wait that out instead of failing every step after it.
    """
    engine = create_engine(url, connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS})
    deadline = clock() + timeout_seconds
    delay = 10.0
    try:
        while True:
            try:
                with engine.connect():
                    return
            except OperationalError as exc:
                left = deadline - clock()
                if left <= 0:
                    raise
                pause = min(delay, left)
                log.warning("database unreachable, retrying in %.0f s: %s", pause, exc.orig)
                sleep(pause)
                delay = min(delay * 2, 60.0)
    finally:
        engine.dispose()
