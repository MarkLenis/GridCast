"""Watchdog checks and the daily run report, both read from the database only."""

from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import Connection

from gridcast.data.baseline import NAIVE_SOURCE, NAIVE_VERSION
from gridcast.domain.contract import ForecastRun, local_date, local_day_bounds
from gridcast.domain.metrics import skill_score
from gridcast.domain.weather import known_at
from gridcast.probe import Check
from gridcast.settings import Settings
from gridcast.storage import repository

DAILY_COMMANDS = ("ingest", "weather", "naive", "evaluate")


def watchdog(settings: Settings, conn: Connection, now: datetime) -> list[Check]:
    run = ForecastRun.issued_on(now)
    today = local_date(now)
    checks = []

    has_forecast = repository.forecast_exists(conn, NAIVE_SOURCE, NAIVE_VERSION, run.target_day)
    checks.append(Check("forecast_tomorrow", has_forecast, f"naive forecast for {run.target_day}"))

    latest = repository.latest_measured(conn)
    lag = timedelta(minutes=settings.watchdog_max_load_lag_minutes)
    fresh = latest is not None and latest >= run.data_cutoff - lag
    checks.append(Check("load_fresh", fresh, f"latest measured {latest}, cutoff {run.data_cutoff}"))

    archived = repository.weather_archived(conn, today)
    checks.append(Check("weather_archived", archived, f"weather forecast issued on {today}"))

    start, end = local_day_bounds(run.target_day)
    rows = repository.read_day_ahead_weather(conn, start, end)
    hours = known_at(rows, run.issued_at)
    known = int(hours["temperature"].notna().sum()) if "temperature" in hours else 0
    expected = (end - start) // timedelta(hours=1)
    checks.append(
        Check(
            "day_ahead_weather",
            known == expected,
            f"{known} of {expected} hours of {run.target_day} known at the issue time",
        )
    )

    failed = []
    for command in DAILY_COMMANDS:
        last = repository.last_run(conn, command)
        if last is None or last["status"] != "ok" or local_date(last["started_at"]) != today:
            failed.append(command)
    detail = f"not ok today: {', '.join(failed)}" if failed else "all daily steps ok today"
    checks.append(Check("daily_runs_ok", not failed, detail))
    return checks


def _skill(scores: pd.DataFrame) -> pd.Series:
    """1 - MAE / MAE of the naive baseline on the same day."""
    naive = scores[scores["source"] == NAIVE_SOURCE].set_index("target_day")["mae"]
    reference = scores["target_day"].map(naive)
    return pd.Series(
        [skill_score(m, r) for m, r in zip(scores["mae"], reference, strict=True)],
        index=scores.index,
    )


def daily_report(conn: Connection, now: datetime, days: int = 7) -> str:
    """Markdown summary for the GitHub job page."""
    run = ForecastRun.issued_on(now)
    latest = repository.latest_measured(conn)
    lines = [
        f"## GridCast daily run, {local_date(now)}",
        "",
        f"- Latest measured load: {latest:%Y-%m-%d %H:%M} UTC" if latest else "- No load stored",
    ]
    forecasts = repository.read_forecasts(conn, run.target_day)
    for (source, version), rows in forecasts.groupby(["source", "model_version"]):
        lines.append(
            f"- Forecast for {run.target_day}: `{source}/{version}`, {len(rows)} intervals"
        )
    if forecasts.empty:
        lines.append(f"- **No forecast for {run.target_day}**")

    scores = repository.read_scores(conn, run.issue_day - timedelta(days=days), run.issue_day)
    lines += ["", f"### Scores, last {days} days", ""]
    if scores.empty:
        lines.append("No scored days yet.")
        return "\n".join(lines) + "\n"
    scores["skill"] = _skill(scores)
    lines += [
        "| Day | Series | MAE, MW | Skill vs naive | P10-P90 coverage |",
        "|---|---|---:|---:|---:|",
    ]
    for row in scores.itertuples():
        skill = "" if pd.isna(row.skill) else f"{row.skill:.3f}"
        coverage = "" if pd.isna(row.coverage) else f"{row.coverage:.0%}"
        series = f"{row.source}/{row.model_version}"
        lines.append(f"| {row.target_day} | {series} | {row.mae:.0f} | {skill} | {coverage} |")
    return "\n".join(lines) + "\n"
