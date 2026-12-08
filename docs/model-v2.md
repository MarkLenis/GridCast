# Model v2: weather

v1.1 reached a ceiling with calendar and load lags alone: tuning stopped helping and its worst
days (cold snaps, Christmas, sunny middays) all follow the weather. v2 adds the day-ahead
weather forecast that was known at the 09:00 issue time. Step-by-step run with charts:
[`notebooks/model_v2.ipynb`](../notebooks/model_v2.ipynb).

## Weather that is honest at 09:00

Day D is forecast at 09:00 Brussels on D-1, so a weather feature for D may only hold what a
weather forecast said by then. Actual weather, or forecasts from later runs, would make the
backtest look better than serving can be.

Source: Open-Meteo previous-runs archive, `<variable>_previous_day2`, the value forecast about
48 hours before each hour (lead times 48 h and more of each model run). For every hour of D that
run was out before 09:00 on D-1. `_previous_day1` (about 24 hours before) leaks: for the evening
of D it comes from runs started in the evening of D-1. The archive is complete from
2024-01-20; v2 uses it from 2024-02-01 (`DAY_AHEAD_FROM`).

Compared with the ERA5 reanalysis (actual weather) on the same hours, five-point average,
2024-01-20 to 2026-12-07:

| Series | Temperature MAE | Temperature bias | Radiation MAE | Radiation bias |
|---|---|---|---|---|
| `previous_day2` (used) | 0.65 °C | +0.01 °C | 19 W/m² | +3 W/m² |
| `previous_day1` | 1.23 °C | +0.98 °C | 26 W/m² | -9 W/m² |
| no suffix (run start) | 1.04 °C | +0.93 °C | 22 W/m² | -7 W/m² |

The day-2 series is the closest to the reanalysis: Open-Meteo's `best_match` blends other
models at short leads, and those run about 1 °C warmer than ERA5 here. Training and serving
both use the day-2 series, so they see the same blend.

Points: Brussels, Antwerp, Ghent, Charleroi and Liege, each standing for the provinces around
it and weighted by their population (2.8, 2.8, 2.8, 1.8, 1.4 million), `domain.weather.POINTS`.
Variables: temperature, shortwave radiation, cloud cover, wind speed at 10 m.

## Features

Built by `build_features(load, days, weather)` from weather per 15-minute interval
(instantaneous values interpolated between hours, the hourly radiation mean held over its hour).

| Feature | Meaning | v2 |
|---|---|---|
| `temperature` | forecast temperature at the interval | yes |
| `temp_mean`, `temp_mean_d1` | daily mean of D and of D-1 (buildings react with a delay) | yes |
| `temp_ref_delta`, `temp_d7_delta` | D's mean minus that of the reference days and of D-7: the load lags carry the weather of their own days | yes |
| `solar`, `solar_ref_delta` | radiation at the interval, and minus the reference days' at that slot | no |
| `cloud_cover`, `wind_speed` | at the interval | no |

A daily mean needs 90 % of the day's intervals. Weather after D never changes D's features
(test and notebook check).

## Experiments (December 2026)

Same method as for v1.1: chosen on the 52 weeks to 2025-11-30, confirmed on the 52 weeks to
2026-12-06, rolling origin with 4-week retraining, MAE in MW, change against v1.1 on the same
weeks (292.0 and 293.8). Seed noise is about 0.5 %.

Training window, temperature features:

| Weather before February 2024 | Selection | Confirmation | Christmas (sel / conf) |
|---|---|---|---|
| none, 10 years with missing weather | 274.9 (-5.9 %) | 255.5 (-13.1 %) | 291 / 299 |
| none, only the 2.5 weather years | 307.3 (+5.2 %) | 275.2 (-6.3 %) | 656 / 263 |
| **ERA5 reanalysis, 10 years** | **249.1 (-14.7 %)** | **244.6 (-16.7 %)** | **194 / 245** |
| bound: ERA5 for the target days too (leaks) | - | 241.5 (-17.8 %) | - / 253 |

Ten years with reanalysis wins clearly: the model learns how load answers to temperature from
ten winters instead of two, while every backtest and served day still uses forecasts. Missing
weather before 2024 halves the gain on the selection year (only one winter with weather), and
the short window loses the load history that v1 needed (Christmas 656). With actual weather
for the target days the model would gain only one more percent: the day-ahead temperature is
good enough.

Weather variables, 10 years with reanalysis:

| Set | Selection | Confirmation | Kept |
|---|---|---|---|
| **temperature** | **249.1 (-14.7 %)** | **244.6 (-16.7 %)** | **v2** |
| + radiation | 252.1 (-13.7 %) | 251.1 (-14.5 %) | no |
| + radiation, cloud, wind | 249.5 (-14.6 %) | 257.1 (-12.5 %) | no |
| + wind | 247.4 (-15.3 %) | 249.8 (-15.0 %) | no |
| + cloud | 252.4 (-13.6 %) | 246.5 (-16.1 %) | no |
| + radiation, forecasts only (missing before 2024) | 248.9 (-14.8 %) | 245.2 (-16.5 %) | no |

No addition beats temperature alone on both years by more than the noise. These forecasts
differ more from the reanalysis the model trains on (cloud cover runs 10 points lower in the
day-2 series), and radiation trained on forecasts only, without the reanalysis years, changes
nothing. Midday stays the weakest hour; a solar feature may pay off
once the forecast archive is longer, or with a PV-capacity trend.

These experiments switched from reanalysis to forecasts at 2024-03-01; the code uses
2024-02-01, which gives 249.3 (-14.6 %) and 245.2 (-16.5 %) for v2.

## Backtest of v2

Last 52 weeks (2025-12-08 to 2026-12-06), the same weeks and data as v1.1 in
`docs/model-v1.md`; from the notebook run.

| Slice | MAE v1.1 | MAE v2 | Change | v2 vs naive | vs Elia week-ahead | vs Elia day-ahead | Coverage v2 |
|---|---|---|---|---|---|---|---|
| all | 294 | 245 | -16.5 % | +0.47 | +0.29 | +0.20 | 0.80 |
| workday | 303 | 250 | -17.4 % | +0.47 | +0.29 | +0.21 | 0.80 |
| weekend | 269 | 233 | -13.4 % | +0.39 | +0.25 | +0.12 | 0.80 |
| holiday | 326 | 249 | -23.6 % | +0.75 | +0.56 | +0.50 | 0.80 |
| christmas | 472 | 246 | -47.9 % | +0.44 | +0.60 | +0.53 | 0.94 |
| peak 17-20h | 308 | 252 | -18.2 % | +0.49 | +0.31 | +0.19 | 0.80 |
| winter | 330 | 223 | -32.3 % | +0.59 | +0.37 | +0.28 | 0.86 |
| spring | 248 | 224 | -9.4 % | +0.43 | +0.32 | +0.24 | 0.78 |
| summer | 325 | 283 | -12.9 % | +0.45 | +0.19 | +0.10 | 0.75 |
| autumn | 274 | 250 | -8.9 % | +0.38 | +0.30 | +0.17 | 0.81 |

MAE by month:

| Month | 12.25 | 01.26 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 | 11 | 12.26 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| v1.1 | 340 | 400 | 256 | 265 | 237 | 241 | 360 | 341 | 274 | 281 | 206 | 338 | 268 |
| v2 | 246 | 215 | 211 | 212 | 230 | 231 | 287 | 317 | 245 | 271 | 214 | 266 | 225 |
| Elia day-ahead | 394 | 347 | 210 | 271 | 321 | 296 | 335 | 318 | 294 | 302 | 239 | 365 | 258 |

v2 improves every slice and every hour of the day, and 12 of 13 months; October is the one
month it is worse than v1.1 (214 against 206). The gain is largest where v1.1 failed: winter,
Christmas and the coldest 10 % of days (472 to 270 MW). It now beats Elia's day-ahead forecast,
issued 9 hours later, by 20 %, and ties it only in February and July. Summer middays remain the
largest errors. Weather features carry 13 % of the gain in the final model.

Gate: v2 passes against v1.1 as champion (skill vs naive +0.47, coverage 0.80, MAE 245.2 vs
293.8 on 364 days, limit 296.8). On the selection year (52 weeks to 2025-11-30) v2 scores
249.3 against 292.0 (-14.6 %) and passes as well.

## Serving

- The daily `weather` step (06:15 UTC, before the issue time) stores the national day-2 series
  from 92 days back to tomorrow in `day_ahead_weather`. The first value of each hour is kept; a
  later fetch only fills a missing one.
- The API computes a v2 forecast with that weather. For the target day it uses only values
  fetched before the issue time, so a late fetch cannot leak. Without them the model refuses and
  the fallback chain answers (Elia, then naive), marked degraded.
- `gridcast watchdog` fails when tomorrow's weather is not complete at the issue time.
- At 06:15 UTC the day-2 series already covers every hour of tomorrow (checked 2026-12-07 at
  23:00 UTC: values up to 48 hours ahead).

## Training in Azure ML

The `train` workflow runs `gridcast weather-history` (Open-Meteo, past years cached between
runs) and `gridcast snapshot --weather`, so the data asset carries the weather per interval and
its version covers it. If Open-Meteo fails, the snapshot has no weather and only `v1`/`v1.1`
can train. The gate compares v2 with the champion's feature set on the same weeks (kind
`new_version`); after a pass v2 needs its shadow period.

## Reproduce

```
curl -o data/ods001.parquet \
  https://opendata.elia.be/api/explore/v2.1/catalog/datasets/ods001/exports/parquet
uv run gridcast weather-history --out data/weather.parquet
uv run gridcast backtest --workers 4 --features v1.1 --out models/backtest/v1.1
uv run gridcast backtest --workers 4 --features v2 --weather data/weather.parquet --out models/backtest/v2
uv run gridcast gate --candidate models/backtest/v2 --champion models/backtest/v1.1
```

Open-Meteo limits free use per IP and day; shared cloud IPs often hit it (HTTP 429). The
command waits and retries, keeps finished years in `.data/open-meteo`, and can be run again.
