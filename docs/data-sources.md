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
- `ods002` does not contain yesterday, so at 09:00 the cutoff data must come from elsewhere.
  `ods001` is refreshed in one daily batch: dataset metadata shows `data_processed`
  09:48 UTC with measurements up to 09:00 UTC that day. At 09:00 Brussels it therefore
  still ends around 09:00 UTC of the day before.
  **Resolution:** the `daily` workflow ingests `ods002` at 22:55 and 23:10 Brussels, keeping all of
  today except the last ~45 minutes (its measurement lag). The last 3-5 intervals of
  yesterday arrive with the ods001 batch, picked up by the 10:30 UTC run. Features that
  need all of yesterday at 09:00 have to tolerate that tail; the naive baseline does not
  need it.
- Measured history has 7 missing intervals in 2015-2026 (4 on 2021-10-31 00:00-01:00 UTC,
  single ones on 2023-08-10, 2023-08-11, 2023-09-11). Validation allows gaps of up to
  8 intervals; affected days count as incomplete and are not scored.
- `weekaheadforecast` is null for 2023-08-09 22:00 to 2023-08-11 21:45 UTC.
- `mostrecentforecast` has one outlier (846 MW) and one interval outside its own band;
  validation checks band order only for the day-ahead forecast.
- Full history as one Parquet file: `/exports/parquet` on `ods001` (22 MB, 419k rows).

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
