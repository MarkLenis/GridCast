"""Data contract for Elia load slices, checked before anything is stored."""

from datetime import date, timedelta

import pandas as pd
import pandera.pandas as pa
from pandera.errors import SchemaErrors

from gridcast.domain.contract import INTERVAL, TIMEZONE, day_intervals
from gridcast.errors import DataValidationError
from gridcast.settings import Settings


def _on_grid(series: pd.Series) -> pd.Series:
    aligned: pd.Series = series.dt.floor(INTERVAL) == series
    return aligned


def _contiguous(frame: pd.DataFrame) -> bool:
    steps = frame["interval_start"].diff().dropna()
    return bool((steps == pd.Timedelta(INTERVAL)).all())


def longest_gap(frame: pd.DataFrame) -> int:
    """Longest run of missing load inside the measured range (trailing nulls excluded)."""
    measured = frame["load_mw"].notna().to_numpy()
    if not measured.any():
        return 0
    last = len(measured) - 1 - int(measured[::-1].argmax())
    longest = run = 0
    for present in measured[: last + 1]:
        run = 0 if present else run + 1
        longest = max(longest, run)
    return longest


def _ordered_band(frame: pd.DataFrame) -> pd.Series:
    low, high = frame["day_ahead_p10"], frame["day_ahead_p90"]
    return low.isna() | high.isna() | (low <= high)


def load_schema(settings: Settings) -> pa.DataFrameSchema:
    def forecast() -> pa.Column:
        return pa.Column(float, pa.Check.in_range(0, settings.forecast_max_mw), nullable=True)

    return pa.DataFrameSchema(
        {
            "interval_start": pa.Column(
                pd.DatetimeTZDtype(unit="ns", tz="UTC"),
                pa.Check(_on_grid, error="not on the 15-minute grid"),
                unique=True,
            ),
            "resolution": pa.Column("string", pa.Check.isin(["PT15M"])),
            "load_mw": pa.Column(
                float,
                pa.Check.in_range(settings.load_min_mw, settings.load_max_mw),
                nullable=True,
            ),
            "day_ahead_p10": forecast(),
            "day_ahead_p50": forecast(),
            "day_ahead_p90": forecast(),
            "week_ahead_p50": forecast(),
            "most_recent_p10": forecast(),
            "most_recent_p50": forecast(),
            "most_recent_p90": forecast(),
        },
        checks=[
            pa.Check(_contiguous, error="gap or step other than 15 minutes"),
            pa.Check(
                lambda frame: longest_gap(frame) <= settings.max_load_gap_intervals,
                error=f"load gap longer than {settings.max_load_gap_intervals} intervals",
            ),
            pa.Check(_ordered_band, error="day-ahead P10 above P90"),
        ],
        strict=True,
        ordered=True,
        coerce=False,
    )


def validate_load(frame: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    """Return the frame if it satisfies the contract, else raise DataValidationError."""
    if frame.empty:
        raise DataValidationError("empty slice")
    try:
        validated: pd.DataFrame = load_schema(settings).validate(frame, lazy=True)
    except SchemaErrors as exc:
        cases = exc.failure_cases
        summary = "; ".join(
            f"{row.column or 'frame'}: {row.check}"
            for row in cases[["column", "check"]].drop_duplicates().head(10).itertuples()
        )
        raise DataValidationError(f"{len(cases)} failures: {summary}") from exc
    return validated


def complete_days(frame: pd.DataFrame) -> list[date]:
    """Local days whose every interval (92, 96 or 100) has measured load."""
    measured = set(frame.loc[frame["load_mw"].notna(), "interval_start"])
    if not measured:
        return []
    first = min(measured).astimezone(TIMEZONE).date()
    last = max(measured).astimezone(TIMEZONE).date()
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    return [day for day in days if measured.issuperset(day_intervals(day))]
