"""Seed the end-to-end test: synthetic load history up to yesterday (Brussels).

Stores it in grid_load the way ingestion does and writes it as an ods001-shaped
Parquet file for `gridcast train`. Run from the repository root:

    PYTHONPATH=. uv run python k8s/e2e/seed.py --days 400 --out .data/e2e/history.parquet
"""

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from gridcast.data.frames import load_frame
from gridcast.domain.contract import local_date
from gridcast.settings import get_settings
from gridcast.storage import repository
from gridcast.storage.db import make_engine
from tests.synthetic import synthetic_raw


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=400)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-db", action="store_true", help="only write the Parquet file")
    args = parser.parse_args()

    today = local_date(datetime.now(UTC))
    raw = synthetic_raw(today - timedelta(days=args.days), args.days)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    raw.to_parquet(args.out)
    if not args.no_db:
        with make_engine(get_settings()).begin() as conn:
            counts = repository.upsert_load(conn, load_frame(raw.to_dict("records")), "ods001")
        print(f"grid_load: {counts.inserted} inserted, {counts.updated} updated")
    print(f"{args.out}: {len(raw)} intervals to {raw['datetime'].max()}")


if __name__ == "__main__":
    main()
