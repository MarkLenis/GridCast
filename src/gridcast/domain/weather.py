"""Day-ahead weather for the load model: national averages per 15-minute interval.

The model sees each day's weather as it was forecast before that day's issue
time (09:00 on the day before). An hourly frame here already holds, for every
hour, the forecast known at the issue time of the local day the hour belongs to;
this module only averages the points and spreads hours over intervals, so
training, backtest and serving share it.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from gridcast.domain.contract import INTERVAL

# Points standing for the provinces around them, weighted by their population (millions):
# Brussels with both Brabants, Antwerp with Limburg, Ghent with both Flanders,
# Charleroi with Namur, Liege with Luxembourg.
POINTS: dict[str, tuple[float, float, float]] = {
    "brussels": (50.85, 4.35, 2.8),
    "antwerp": (51.22, 4.40, 2.8),
    "ghent": (51.05, 3.72, 2.8),
    "charleroi": (50.41, 4.44, 1.8),
    "liege": (50.63, 5.57, 1.4),
}
# Open-Meteo variable -> model name.
VARIABLES = {
    "temperature_2m": "temperature",
    "shortwave_radiation": "solar",
    "cloud_cover": "cloud_cover",
    "wind_speed_10m": "wind_speed",
}
# Open-Meteo radiation is the mean over the hour that ends at the stamp;
# the other variables are instantaneous values at the stamp.
HOUR_MEANS = ("solar",)
HOUR = timedelta(hours=1)


def national(points: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    """Population-weighted mean over the points; a missing point is left out of the weights."""
    if not points:
        raise ValueError("no weather points")
    columns = sorted({c for frame in points.values() for c in frame.columns})
    index = pd.DatetimeIndex(
        sorted(set().union(*(frame.index for frame in points.values()))), name="valid_at"
    )
    total = pd.DataFrame(0.0, index=index, columns=columns)
    weights = pd.DataFrame(0.0, index=index, columns=columns)
    for name, frame in points.items():
        weight = POINTS[name][2]
        values = frame.reindex(index=index, columns=columns)
        total += values.fillna(0.0) * weight
        weights += values.notna() * weight
    return total / weights.where(weights > 0)


def per_interval(hourly: pd.DataFrame) -> pd.DataFrame:
    """Hourly weather spread over 15-minute intervals, indexed by UTC interval start.

    Instantaneous values are interpolated between stamps (at most one hour apart);
    an hourly mean applies to the four intervals of the hour it covers.
    """
    if hourly.empty:
        return pd.DataFrame(columns=hourly.columns, index=pd.DatetimeIndex([], tz="UTC"))
    stamps = pd.DatetimeIndex(hourly.index)
    grid = pd.date_range(stamps.min() - HOUR, stamps.max(), freq=INTERVAL, name="interval_start")
    out = pd.DataFrame(index=grid)
    steps = HOUR // INTERVAL
    for column in hourly.columns:
        values = hourly[column].astype(float)
        if column in HOUR_MEANS:
            starts = values.set_axis(stamps - HOUR)
            out[column] = starts.reindex(grid).ffill(limit=steps - 1)
        else:
            out[column] = values.reindex(grid).interpolate(
                method="time", limit=steps - 1, limit_area="inside"
            )
    return out.astype(np.float64)


def known_at(rows: pd.DataFrame, issued_at: datetime) -> pd.DataFrame:
    """Stored day-ahead rows (valid_at, variable, value, fetched_at) as known at `issued_at`.

    An hour before the issue time counts whenever it was fetched: the archive holds
    forecasts made two days ahead. A later hour counts only if fetched by then.
    """
    if rows.empty:
        return pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC", name="valid_at"))
    valid_at = pd.to_datetime(rows["valid_at"], utc=True)
    fetched_at = pd.to_datetime(rows["fetched_at"], utc=True)
    moment = pd.Timestamp(issued_at)
    kept = rows.assign(valid_at=valid_at)[~((valid_at > moment) & (fetched_at > moment))]
    wide = kept.pivot(index="valid_at", columns="variable", values="value")
    wide.columns.name = None
    return wide.astype(float).sort_index()
