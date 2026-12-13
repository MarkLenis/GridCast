"""Write a sample site snapshot from synthetic data, for `npm run dev` and the browser tests.

Uses the same export as the daily run, on an in-memory store: a year of backtest days, a
daily cycle that started a few weeks ago, runs, decisions, tomorrow's forecast and
synthetic day-ahead prices for today and tomorrow.

    uv run python web/scripts/sample_snapshot.py --out web/public/data
    uv run python web/scripts/sample_snapshot.py --out web/public/data --degraded
"""

import argparse
import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from gridcast.api.chain import ForecastService  # noqa: E402
from gridcast.api.export import META_FILE, export  # noqa: E402
from gridcast.api.prices import PriceFetch  # noqa: E402
from gridcast.api.serving_model import ServingModel  # noqa: E402
from gridcast.api.store import StoredForecast  # noqa: E402
from gridcast.data.backtest import BACKTEST_SOURCE  # noqa: E402
from gridcast.data.evaluation import score  # noqa: E402
from gridcast.domain.contract import TIMEZONE, QuantileForecast, day_intervals, local_date  # noqa: E402
from gridcast.modeling.model import QuantileModel, TrainConfig  # noqa: E402
from gridcast.settings import Settings  # noqa: E402
from gridcast.sources.energy_charts import PricePoint, PriceSeries  # noqa: E402
from tests.api_support import MemoryStore, grid_load  # noqa: E402

HISTORY_DAYS = 400
LIVE_DAYS = 26  # the daily cycle started this many days ago
PROMOTED_DAYS_AGO = 13  # v2 replaced v1.1 then
RUNS = "https://github.com/MarkLenis/GridCast/actions/runs/{}"
Z = 1.2816  # P10/P90 of a normal distribution


def our_forecast(actual: pd.Series, rng: np.random.Generator, error: float) -> pd.DataFrame:
    """P50 off the measured load by a daily bias and a slow wiggle; an 80 % band."""
    n = len(actual)
    wiggle = smooth_noise(rng, n, error)
    p50 = actual.to_numpy() + rng.normal(0, error * 0.5) + wiggle
    width = Z * error * 1.15 * (1 + 0.25 * np.sin(np.linspace(0, 2 * np.pi, n)))
    return pd.DataFrame({"p10": p50 - width, "p50": p50, "p90": p50 + width}, index=actual.index)


def stored(source: str, version: str, issued: datetime, frame: pd.DataFrame) -> StoredForecast:
    rows = tuple(
        QuantileForecast(interval_start=t.to_pydatetime(), p10=r.p10, p50=r.p50, p90=r.p90)
        for t, r in zip(frame.index, frame.itertuples(), strict=True)
    )
    return StoredForecast(source, version, issued, rows)


def score_row(
    day: date, source: str, version: str, actual: pd.Series, f: pd.DataFrame
) -> dict[str, Any]:
    banded = "p10" in f
    s = score(
        actual.to_numpy(),
        f["p50"].to_numpy(),
        f["p10"].to_numpy() if banded else None,
        f["p90"].to_numpy() if banded else None,
    )
    return {
        "target_day": day,
        "source": source,
        "model_version": version,
        "intervals": s.intervals,
        "mae": s.mae,
        "rmse": s.rmse,
        "pinball": s.pinball,
        "coverage": s.coverage,
    }


def run_rows(today: date, now: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def add(workflow: str, command: str, start: datetime, status: str, run: int, **kw: Any) -> None:
        rows.append(
            {
                "id": len(rows) + 1,
                "command": command,
                "trigger": kw.get("trigger", "schedule"),
                "status": status,
                "started_at": start,
                "finished_at": start + timedelta(seconds=kw.get("seconds", 70)),
                "target_day": None,
                "detail": {
                    "workflow": workflow,
                    **({"error": kw["error"]} if "error" in kw else {}),
                },
                "run_url": RUNS.format(run),
            }
        )

    run = 9000
    for k in range(29, -1, -1):
        day = today - timedelta(days=k)
        morning = datetime.combine(day, time(6, 15), UTC)
        run += 1
        if k == 24:
            add(
                "daily",
                "ingest",
                morning,
                "failed",
                run,
                seconds=95,
                error="Elia returned an incomplete batch (88 of 96 intervals)",
            )
        else:
            for i, command in enumerate(("ingest", "weather", "naive", "evaluate")):
                add("daily", command, morning + timedelta(minutes=i), "ok", run, seconds=40 + 9 * i)
        if k == 23:  # someone re-ran it by hand the next morning
            run += 1
            add("daily", "ingest", morning + timedelta(hours=2), "ok", run, trigger="manual")
        if k > 0 or now > morning + timedelta(hours=6):
            run += 1
            failed = k == 24
            add(
                "watchdog",
                "watchdog",
                morning + timedelta(hours=6),
                "failed" if failed else "ok",
                run,
                seconds=25,
                **({"error": "tomorrow's forecast is missing"} if failed else {}),
            )
        if day.weekday() == 0:
            run += 1
            add("train", "train", datetime.combine(day, time(11), UTC), "ok", run, seconds=41 * 60)
    return rows


def decision_rows(today: date) -> list[dict[str, Any]]:
    def at(days_ago: int, hour: int) -> datetime:
        return datetime.combine(today - timedelta(days=days_ago), time(hour), UTC)

    def gate(name: str, detail: str, mae: float) -> dict[str, Any]:
        return {
            "numbers": {"mae_model": mae, "skill_naive": 0.47, "coverage_model": 0.8},
            "checks": [{"name": name, "ok": "rejected" not in detail, "detail": detail}],
        }

    return [
        {
            "decided_at": at(20, 11),
            "kind": "gate_rejected",
            "model_version": None,
            "features": "v2",
            "summary": "calibrated_interval: P10-P90 coverage 0.680, allowed 0.70..0.90",
            "detail": gate("calibrated_interval", "rejected", 251.0),
            "run_url": RUNS.format(9100),
        },
        {
            "decided_at": at(PROMOTED_DAYS_AGO + 1, 11),
            "kind": "gate_passed",
            "model_version": "3",
            "features": "v2",
            "summary": "not_worse_than_champion: "
            "MAE 245.2 vs champion 293.8 MW on 364 days, limit 296.8",
            "detail": gate("not_worse_than_champion", "passed", 245.2),
            "run_url": RUNS.format(9101),
        },
        {
            "decided_at": at(PROMOTED_DAYS_AGO, 12),
            "kind": "promoted",
            "model_version": "3",
            "features": "v2",
            "summary": "canary at 10 % for 24 h: MAE 236 MW, champion 288 MW",
            "detail": {},
            "run_url": None,
        },
        {
            "decided_at": at(6, 11),
            "kind": "gate_rejected",
            "model_version": None,
            "features": "v2",
            "summary": "not_worse_than_champion: "
            "MAE 249.9 vs champion 245.2 MW on 364 days, limit 247.7",
            "detail": gate("not_worse_than_champion", "rejected", 249.9),
            "run_url": RUNS.format(9102),
        },
    ]


def smooth_noise(rng: np.random.Generator, n: int, sd: float) -> np.ndarray:
    return np.convolve(rng.normal(0, sd, n + 11), np.ones(12) / np.sqrt(12), "valid")[:n]


def weather_like(frame: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Give each day its own level, as weather does, so that last week is a weaker guess;
    Elia's forecasts follow it with errors of about their real size."""
    out = frame.copy()
    stamps = pd.DatetimeIndex(out.index)
    days = stamps.tz_convert(TIMEZONE).normalize()
    codes, uniques = pd.factorize(days)
    # One level per day, blended into the next over the day: no jumps at midnight.
    level = np.cumsum(rng.normal(0, 180, len(uniques))) * 0.3 + rng.normal(0, 300, len(uniques))
    position = codes + (stamps - days).total_seconds().to_numpy() / 86_400
    load = out["load_mw"].to_numpy() + np.interp(position, np.arange(len(uniques)) + 0.5, level)
    n = len(load)
    day_ahead = load + rng.normal(0, 300, len(uniques))[codes] + smooth_noise(rng, n, 260)
    week_ahead = load + rng.normal(0, 360, len(uniques))[codes] + smooth_noise(rng, n, 280)
    out["load_mw"] = load
    out["day_ahead_p50"] = day_ahead
    out["day_ahead_p10"] = day_ahead - 420
    out["day_ahead_p90"] = day_ahead + 450
    out["week_ahead_p50"] = week_ahead
    return out


def build(now: datetime, degraded: bool) -> MemoryStore:
    rng = np.random.default_rng(7)
    today = local_date(now)
    first = today - timedelta(days=HISTORY_DAYS)
    tomorrow = today + timedelta(days=1)
    truth = weather_like(grid_load(first, HISTORY_DAYS + 2), rng)  # through tomorrow
    load = truth.copy()
    load.loc[load.index >= pd.Timestamp(now) - pd.Timedelta(hours=1), "load_mw"] = np.nan

    live_since = today - timedelta(days=LIVE_DAYS)
    promoted = today - timedelta(days=PROMOTED_DAYS_AGO)
    forecasts: list[StoredForecast] = []
    scores: list[dict[str, Any]] = []
    for offset in range(HISTORY_DAYS + 2):  # through tomorrow
        day = first + timedelta(days=offset)
        index = pd.DatetimeIndex(day_intervals(day))
        actual = truth["load_mw"].reindex(index)
        issued = datetime.combine(day - timedelta(days=1), time(9), TIMEZONE)
        if day < live_since:
            source, version, error = BACKTEST_SOURCE, "v2", 275.0
            issued = datetime.combine(live_since, time(3), UTC)
        else:
            source, version = "model", "v2" if day > promoted else "v1.1"
            error = 275.0 if version == "v2" else 330.0
            if day == tomorrow:
                issued = now - timedelta(minutes=10)
        ours = our_forecast(actual, rng, error)
        if not (degraded and day == tomorrow):
            forecasts.append(stored(source, version, issued, ours))
        week_ago = truth["load_mw"].reindex(index - pd.Timedelta(days=7)).to_numpy()
        naive = pd.DataFrame(
            {"p50": week_ago, "p10": week_ago - 600, "p90": week_ago + 600}, index=index
        )
        if offset >= 7:
            forecasts.append(stored("naive", "weekly-v1", issued, naive))
        if day >= today or offset < 7:
            continue
        elia = truth.reindex(index)
        da = elia[["day_ahead_p10", "day_ahead_p50", "day_ahead_p90"]].set_axis(
            ["p10", "p50", "p90"], axis=1
        )
        scores += [
            score_row(day, source, version, actual, ours),
            score_row(day, "elia", "day_ahead", actual, da),
            score_row(
                day,
                "elia",
                "week_ahead",
                actual,
                elia[["week_ahead_p50"]].set_axis(["p50"], axis=1),
            ),
            score_row(day, "naive", "weekly-v1", actual, naive),
        ]
    memory = MemoryStore(load, forecasts, pd.DataFrame(scores))
    memory.run_rows = run_rows(today, now)
    memory.decision_rows = decision_rows(today)
    return memory


def synthetic_prices(now: datetime, tomorrow_published: bool) -> PriceFetch:
    """Quarter-hour prices with morning and evening peaks and a midday solar dip, EUR/MWh;
    weekends lower, with a few negative quarters at noon."""

    def fetch(first: date, last: date) -> PriceSeries:
        points: list[PricePoint] = []
        day = first
        while day <= last and (tomorrow_published or day <= local_date(now)):
            rng = np.random.default_rng(day.toordinal())
            stamps = day_intervals(day)
            hours = np.array(
                [
                    (t.astimezone(TIMEZONE).hour * 60 + t.astimezone(TIMEZONE).minute) / 60
                    for t in stamps
                ]
            )
            weekend = day.weekday() >= 5
            level = (60.0 if weekend else 95.0) + rng.normal(0, 12)
            curve = (
                level
                + 55 * np.exp(-(((hours - 8.25) / 1.6) ** 2))
                + 80 * np.exp(-(((hours - 18.5) / 2.0) ** 2))
                - (85 if weekend else 50) * np.exp(-(((hours - 13.0) / 2.2) ** 2))
                - 25 * np.exp(-(((hours - 3.5) / 2.5) ** 2))
            )
            prices = curve + smooth_noise(rng, len(stamps), 4.0) + rng.normal(0, 3, len(stamps))
            points += [
                PricePoint(t, round(float(p), 2)) for t, p in zip(stamps, prices, strict=True)
            ]
            day += timedelta(days=1)
        return PriceSeries("BE", now, tuple(points))

    return fetch


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    now = datetime.now(UTC).replace(microsecond=0)
    parser.add_argument(
        "--now",
        type=datetime.fromisoformat,
        default=now,
        help="the export time, ISO with offset (default: now)",
    )
    parser.add_argument(
        "--degraded",
        action="store_true",
        help="no model forecast and no day-ahead prices for tomorrow",
    )
    args = parser.parse_args()
    now = args.now.astimezone(UTC)
    store = build(now, args.degraded)
    # A stand-in for the champion: tomorrow's forecast is stored, so it is never computed.
    model = QuantileModel(
        TrainConfig(feature_set="v2"), {}, margin=310.0, metadata={"version": "v2"}
    )
    serving = ServingModel(model, "v2")
    settings = Settings(api_key=None)
    service = ForecastService(store, serving, settings, clock=lambda: now)  # type: ignore[arg-type]
    prices = synthetic_prices(now, tomorrow_published=not args.degraded)
    meta = export(service, settings, args.out, prices)
    meta["exported_at"] = now.isoformat()  # the sample's clock, not the machine's
    (args.out / META_FILE).write_text(json.dumps(meta, separators=(",", ":")) + "\n")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
