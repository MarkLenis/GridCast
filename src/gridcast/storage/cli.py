"""`gridcast db upgrade|downgrade`: apply Alembic migrations."""

import argparse

from gridcast.settings import get_settings
from gridcast.storage import db


def _upgrade(args: argparse.Namespace) -> int:
    url = get_settings().database_url.get_secret_value()
    if args.wait > 0:
        db.wait_until_reachable(url, args.wait)
    db.upgrade(url, args.revision)
    return 0


def _downgrade(args: argparse.Namespace) -> int:
    db.downgrade(get_settings().database_url.get_secret_value(), args.revision)
    return 0


def register(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    database = commands.add_parser("db", help="database migrations")
    actions = database.add_subparsers(dest="action", required=True)
    upgrade = actions.add_parser("upgrade", help="migrate to a revision, default head")
    upgrade.add_argument("revision", nargs="?", default="head")
    upgrade.add_argument(
        "--wait",
        type=float,
        default=0,
        metavar="SECONDS",
        help="retry the connection this long before migrating, default 0",
    )
    upgrade.set_defaults(handler=_upgrade)
    downgrade = actions.add_parser("downgrade", help="migrate down to a revision")
    downgrade.add_argument("revision")
    downgrade.set_defaults(handler=_downgrade)
