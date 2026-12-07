# Data sources: probe results

Probed on 2026-12-07 at 19:05 UTC (20:05 Brussels). Re-run any time with `gridcast probe`.

## Elia Open Data

API: Opendatasoft Explore v2.1, no key, licence "Elia Open Data Licence".

| Dataset | Window | Load field | Notes |
|---|---|---|---|
| `ods001` | 2015-01-01 to +7 days, 419k rows | `totalload` | Refreshed in batches; at 19:05 UTC last measured interval was 09:00 UTC, processed 09:48 UTC |
| `ods002` | local midnight today to +7 days (672 rows) | `measured` | Measured lag about 45 minutes |

Both carry `dayaheadforecast`, `weekaheadforecast`, `mostrecentforecast` and P10/P90 bands.

Findings:

- Week-ahead forecast history exists in `ods001` back to 2015, so it can be both a benchmark and a feature.
- Week-ahead values for tomorrow are present in `ods002` (96/96 intervals) long before 09:00.
- DST days have 92 (2026-03-29) and 100 (2026-10-25) intervals in `ods001`, as the contract expects.
- Yesterday is complete in `ods001` (96/96, no nulls) by the evening.
- **Open:** `ods002` does not contain yesterday, so at 09:00 the cutoff data must come from `ods001`.
  Whether `ods001` already holds all of yesterday at 08:00 UTC depends on its refresh schedule.
  `gridcast probe` at 09:00 Brussels answers this (`elia_history_complete`). If it fails,
  the issue time moves later or the daily run reads yesterday from `ods002` before midnight.

## Open-Meteo

No key; free for non-commercial use.

| API | Use | Coverage found |
|---|---|---|
| `api.open-meteo.com/v1/forecast` | live forecast for tomorrow | hourly and 15-minute temperature |
| `previous-runs-api.open-meteo.com` | true day-ahead archive (`temperature_2m_previous_day1`) | from early 2024 (null on 2024-01-10, complete from 2024-03-01) |
| `historical-forecast-api.open-meteo.com` | stitched short-range forecasts | from 2021-03 (null in 2016) |
| `archive-api.open-meteo.com` | reanalysis (actual weather) | from 2015 |

Consequence for model v2: about 2.5 years of honest day-ahead temperature are available,
so v2 can be trained on archived forecasts rather than actual temperature.
