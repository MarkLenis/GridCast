# Model v1 and v1.1

Day-ahead P10/P50/P90 under the [forecast contract](../README.md#forecast-contract):
issued 09:00 Brussels on D-1 for target day D. At that time ods001 still ends on the
morning of D-2 and the rest of D-2 comes from ods002 read late in the evening, so the
model uses D-2 only before 22:00 local and older days in full.

## Features

Built by `gridcast.domain.features.build_features`, the only feature code.

| Group | Features | Sets |
|---|---|---|
| Calendar | local 15-min slot, weekday, day of year, public holiday, bridge day, Christmas school holidays | v1, v1.1 |
| Load | same slot on D-2 (before 22:00) and D-7, mean of the same slot on D-7/14/21/28, mean of D-2 before 22:00, daily mean of D-7 | v1, v1.1 |
| Reference days | same slot on the latest reference day and mean over four, mean level of the four | v1.1 |
| Last whole day | same slot on D-3, also after 22:00 | v1.1 |

Lags are taken by local day and slot, so DST days line up by wall-clock time.
Christmas school holidays: two weeks from the Monday of the week of 25 December
(the Monday after when it falls on a weekend), checked against the published
Flemish dates for 2022-2029.

Reference days are recent whole days (D-3 or older) that behave like D:

- public holiday: the last four ordinary Sundays;
- Christmas holiday day: the last four days of the same weekday that are not public holidays;
- any other day: the last four days of the same weekday that are not holidays, bridge days
  or Christmas holidays, so the week after a holiday is not compared with the holiday.

## Model

- LightGBM, one booster per quantile, 400 rounds, fixed seed, single thread (reproducible).
- Trained on the last 10 years of target days.
- The last 28 training days are held out to calibrate the interval: P10 and P90 are moved
  out by one margin so that P10-P90 covers 80 % of those days (split conformal).
- Feature set `no-weekday` (no weekday, no weekly lags) is the control model that must fail the gate.
- Off by default, measured below: `recency_half_life_years` (sample weights halve every N years
  back) and `refit` (fit the boosters again on all days after the margin is set).

## Benchmarks

| Name | Source | Available at 09:00 |
|---|---|---|
| naive | same slot one week earlier | yes |
| Elia week-ahead | `weekaheadforecast` | yes, the fair competitor |
| Elia day-ahead | `dayaheadforecast`, P10/P90 bands | no, issued 18:00: upper bar |

## Promotion gate

`gridcast gate` passes a candidate backtest only if all hold:

1. Every day complete under the contract, P10 <= P50 <= P90, values 3,000-20,000 MW.
2. Skill score against naive above zero.
3. P10-P90 coverage between 0.70 and 0.90.
4. MAE on the same days at most 1 % above the champion's, on at least 28 common days.

Thresholds live in `settings.py` (`GRIDCAST_GATE_*`) and are starting values.

## Backtest

Rolling origin over the 52 weeks up to the last complete day: retrain every 4 weeks on the load
known at the first run of the block, forecast its days one by one with each day's own features.
A whole year puts every season, holiday and Christmas in the gate. `--retrain-every 1` retrains
weekly; `--workers N` trains blocks in parallel with identical results.
Step-by-step run with charts: `notebooks/model_v1.ipynb`.
ods001 downloaded 2026-12-07; MAE in MW, skill = 1 - MAE / MAE of the benchmark.

Last 52 weeks (2025-12-08 to 2026-12-06):

| Slice | MAE v1 | MAE v1.1 | v1.1 vs naive | vs Elia week-ahead | vs Elia day-ahead | Coverage v1 / v1.1 |
|---|---|---|---|---|---|---|
| all | 297 | 294 | +0.36 | +0.15 | +0.04 | 0.79 / 0.79 |
| workday | 303 | 303 | +0.36 | +0.14 | +0.04 | 0.78 / 0.78 |
| weekend | 272 | 269 | +0.29 | +0.14 | -0.02 | 0.80 / 0.80 |
| holiday | 393 | 326 | +0.67 | +0.43 | +0.34 | 0.70 / 0.70 |
| christmas | 480 | 472 | -0.07 | +0.24 | +0.10 | 0.78 / 0.83 |
| peak 17-20h | 306 | 308 | +0.38 | +0.15 | +0.01 | 0.79 / 0.77 |
| winter | 325 | 330 | +0.39 | +0.06 | -0.06 | 0.82 / 0.84 |
| spring | 257 | 248 | +0.37 | +0.24 | +0.16 | 0.78 / 0.78 |
| summer | 329 | 325 | +0.37 | +0.07 | -0.03 | 0.75 / 0.73 |
| autumn | 277 | 274 | +0.32 | +0.24 | +0.09 | 0.79 / 0.79 |

MAE by month:

| Month | 12.25 | 01.26 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 | 11 | 12.26 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| v1 | 338 | 390 | 261 | 270 | 244 | 256 | 369 | 341 | 278 | 285 | 206 | 342 | 239 |
| v1.1 | 340 | 400 | 256 | 265 | 237 | 241 | 360 | 341 | 274 | 281 | 206 | 338 | 268 |

Gate: v1 passes (skill vs naive +0.36, coverage 0.79); v1.1 passes against v1 as champion
(MAE 293.8 vs 296.8 on 364 days, limit 299.7); the `no-weekday` control fails
(skill vs naive -0.17, MAE 539).

## Improvement experiments (December 2026)

Each idea was chosen on one year and confirmed on the next, both with the backtest above:
selection on the 52 weeks to 2025-11-30, confirmation on the 52 weeks to 2026-12-06.
Changing only the seed moves MAE by about 0.5 %, so smaller gains are noise.

| Variant | Selection MAE | Confirmation MAE | Holidays (sel / conf) | Kept |
|---|---|---|---|---|
| v1 | 293.6 | 296.8 | 230 / 393 | champion |
| v1, other seed | -0.4 % | -0.2 % | 238 / 407 | noise level |
| Recency weights, half-life 1 / 2 / 4 years | +1.8 / +0.3 / +0.3 % | - / -0.7 / - % | 240-251 / 384 | no |
| Reference days, Christmas from earlier years | +1.4 % | - | 181 / - | no: Christmas 442 vs 310 |
| Reference days, Christmas from recent days | -0.4 % | -0.8 % | 210 / 323 | in v1.1 |
| Same slot on D-3 | -0.3 % | -1.0 % | 240 / 392 | in v1.1 |
| **v1.1** (both) | **-0.5 %** | **-1.0 %** | **219 / 326** | **yes** |
| Calibration on 56 / 84 days | -1.1 / -0.2 % | -0.3 / - % | 236 / 404 | no: not confirmed |
| Margin scaled by the raw P10-P90 width | 0.0 % | - | 230 / - | no: pinball +0.3 % |
| Refit after calibration | -0.2 % | -0.7 % | 243 / 395 | option, off |
| v1.1 + refit | -0.6 % | -1.1 % | 205 / 337 | no: twice the training for noise |
| Trend D-2 minus D-9 | +0.9 % | - | 239 / - | no |
| Day of year as sin/cos | +0.8 % | - | 237 / - | no |
| Predict load minus the weekday mean | +1.8 % | - | 217 / - | no |
| 15 / 63 leaves | +1.6 / +0.3 % | - | 261 / 227 | no |
| min_data_in_leaf 50 / 800 | +0.2 / +0.3 % | - | 228 / 244 | no |
| min_data_in_leaf 800 for P10/P90 only | +0.1 % | - | 237 / - | no |
| L2 10, learning rate 0.1, 800 rounds | +0.4 / +0.3 / -0.2 % | - | 215-241 / - | no |

Findings:

- Holidays drive the gain of v1.1: MAE on public holidays falls by 5 % and 17 %, and on the
  day a week after a holiday by 13 % and 3 %. Over a whole year that is about 1 % of MAE.
- Christmas references from earlier years hurt: the level moves between years and the
  break is only two weeks, so the model is better off with recent days.
- Recency weights do not help: the lags and levels already carry the current level, and
  weighting quadruples the training time.
- A longer calibration window or a width-scaled margin does not fix the interval swings between
  months: monthly coverage stays between 0.54 and 0.94 in every variant.
- The v1 hyperparameters are already at a flat optimum: no change beats the seed noise.
- More history helps: going from 4 to 10 years of training cut MAE on an 8-week window by about 15 %.
- Dropping the last two hours of D-2 costs about 2 % MAE (282 to 289 on 8 weeks) and removes a train/serve gap.

Reproduce:

```
curl -o data/ods001.parquet \
  https://opendata.elia.be/api/explore/v2.1/catalog/datasets/ods001/exports/parquet
uv run gridcast backtest --workers 4 --out models/backtest/v1
uv run gridcast backtest --workers 4 --features v1.1 --out models/backtest/v1.1
uv run gridcast backtest --workers 4 --features no-weekday --out models/backtest/control
uv run gridcast gate --candidate models/backtest/v1.1 --champion models/backtest/v1
uv run gridcast gate --candidate models/backtest/control --champion models/backtest/v1
```

v1.1 is promoted the usual way: the `train` workflow with `features: v1.1` backtests it against
the champion's feature set on the same weeks, then it needs its shadow period.
