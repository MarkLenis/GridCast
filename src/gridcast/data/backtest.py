"""Backtest forecasts kept next to live ones, so the site can show days before the
daily cycle started.

A backtest forecast is computed after the fact with the data its day would have had
at the issue time (rolling origin). It is stored under its own source, `backtest`,
with the import time as `issued_at`: never served by the API, never mistaken for a
live forecast, scored by `gridcast evaluate` like any other series.
"""

from datetime import date, datetime

import pandas as pd
from sqlalchemy import Connection

from gridcast.domain.contract import ForecastRun, QuantileForecast, check_forecast, local_date
from gridcast.domain.metrics import P10, P50, P90
from gridcast.errors import ContractViolationError
from gridcast.storage import repository

BACKTEST_SOURCE = "backtest"


def backtest_days(results: pd.DataFrame) -> dict[date, list[QuantileForecast]]:
    """Complete local days of a backtest results frame (indexed by UTC interval start)."""
    frame = results[[P10, P50, P90]].dropna()
    index = pd.DatetimeIndex(frame.index)
    days: dict[date, list[QuantileForecast]] = {}
    for stamp, (p10, p50, p90) in zip(index, frame.itertuples(index=False), strict=True):
        row = QuantileForecast(
            interval_start=stamp.to_pydatetime(),
            p10=min(p10, p50),
            p50=p50,
            p90=max(p90, p50),
        )
        days.setdefault(local_date(row.interval_start), []).append(row)
    complete = {}
    for day, rows in days.items():
        try:
            check_forecast(ForecastRun(day), rows)
        except ContractViolationError:
            continue
        complete[day] = rows
    return complete


def import_backtest(
    conn: Connection, results: pd.DataFrame, model_version: str, issued_at: datetime
) -> list[date]:
    """Store every complete backtest day once; returns the days written."""
    written = []
    for day, rows in sorted(backtest_days(results).items()):
        count = repository.insert_forecast(
            conn,
            source=BACKTEST_SOURCE,
            model_version=model_version,
            target_day=day,
            issued_at=issued_at,
            data_cutoff=ForecastRun(day).data_cutoff,
            rows=rows,
        )
        if count:
            written.append(day)
    return written
