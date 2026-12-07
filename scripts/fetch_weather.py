"""Fetch Open-Meteo weather history for Belgian points into raw JSON files (stdlib only)."""

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

POINTS = {
    "brussels": (50.85, 4.35),
    "antwerp": (51.22, 4.40),
    "ghent": (51.05, 3.72),
    "charleroi": (50.41, 4.44),
    "liege": (50.63, 5.57),
}
BASE = ("temperature_2m", "shortwave_radiation", "cloud_cover", "wind_speed_10m")
PREVIOUS = [f"{v}{s}" for v in BASE for s in ("", "_previous_day1", "_previous_day2")]
SOURCES = {
    "previous": (
        "https://previous-runs-api.open-meteo.com/v1/forecast",
        PREVIOUS,
        date(2024, 1, 1),
    ),
    "archive": ("https://archive-api.open-meteo.com/v1/archive", list(BASE), date(2014, 12, 1)),
}


def get(url: str, params: dict[str, str]) -> bytes:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    for attempt in range(8):
        try:
            with urllib.request.urlopen(full, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()[:300]
            print(f"HTTP {exc.code} {body!r} attempt {attempt}", flush=True)
            if exc.code not in (429, 500, 502, 503, 504) or b"Daily" in body:
                raise
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"{exc} attempt {attempt}", flush=True)
        time.sleep(min(120, 15 * 2**attempt))
    raise RuntimeError(f"giving up on {full}")


def main(out: Path, end: date, only: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for source, (url, variables, start) in SOURCES.items():
        for name, (lat, lon) in POINTS.items():
            if name != only:
                continue
            year_start = start
            while year_start <= end:
                year_end = min(end, date(year_start.year, 12, 31))
                path = out / source / name / f"{year_start}_{year_end}.json"
                if not path.exists():
                    params = {
                        "latitude": str(lat),
                        "longitude": str(lon),
                        "hourly": ",".join(variables),
                        "start_date": year_start.isoformat(),
                        "end_date": year_end.isoformat(),
                        "timezone": "UTC",
                    }
                    body = get(url, params)
                    json.loads(body)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(body)
                    print(f"{path} {len(body)} bytes", flush=True)
                    time.sleep(2)
                year_start = year_end + timedelta(days=1)


if __name__ == "__main__":
    if sys.argv[3] == "probe":
        lat, lon = POINTS["brussels"]
        params = {
            "latitude": str(lat),
            "longitude": str(lon),
            "hourly": "temperature_2m_previous_day1,temperature_2m_previous_day2",
            "past_days": "2",
            "forecast_days": "3",
            "timezone": "UTC",
        }
        print(get(SOURCES["previous"][0], params).decode())
    else:
        main(Path(sys.argv[1]), date.fromisoformat(sys.argv[2]), sys.argv[3])
