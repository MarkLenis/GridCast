# Model v1

Day-ahead P10/P50/P90 under the [forecast contract](../README.md#forecast-contract):
issued 09:00 Brussels on D-1 for target day D. At that time ods001 still ends on the
morning of D-2 and the rest of D-2 comes from ods002 read late in the evening, so the
model uses D-2 only before 22:00 local and older days in full.

## Features

Built by `gridcast.domain.features.build_features`, the only feature code.

| Group | Features |
|---|---|
| Calendar | local 15-min slot, weekday, day of year, public holiday, bridge day, Christmas school holidays |
| Load | same slot on D-2 (before 22:00) and D-7, mean of the same slot on D-7/14/21/28, mean of D-2 before 22:00, daily mean of D-7 |

Lags are taken by local day and slot, so DST days line up by wall-clock time.
Christmas school holidays: two weeks from the Monday of the week of 25 December
(the Monday after when it falls on a weekend), checked against the published
Flemish dates for 2022-2029.

## Model

- LightGBM, one booster per quantile, 400 rounds, fixed seed, single thread (reproducible).
- Trained on the last 10 years of target days.
- The last 28 training days are held out to calibrate the interval: P10 and P90 are moved
  out by one margin so that P10-P90 covers 80 % of those days (split conformal).
- Feature set `no-weekday` (no weekday, no weekly lags) is the control model that must fail the gate.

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
4. MAE on the same days at most 1 % above the champion's.

Thresholds live in `settings.py` (`GRIDCAST_GATE_*`) and are starting values.

## Backtest

Rolling origin over 8 weeks: retrain before each week on the load known at its first run,
forecast its days one by one. Step-by-step run with charts: `notebooks/model_v1.ipynb`.
ods001 downloaded 2026-12-07; MAE in MW, skill = 1 - MAE / MAE of the benchmark.

Last 8 weeks (2026-10-12 to 2026-12-06):

| Slice | MAE v1 | vs naive | vs Elia week-ahead | vs Elia day-ahead | P10-P90 coverage |
|---|---|---|---|---|---|
| all | 289 | +0.39 | +0.28 | +0.08 | 0.76 |
| workday | 310 | +0.39 | +0.26 | +0.08 | 0.73 |
| weekend | 222 | +0.40 | +0.38 | +0.12 | 0.88 |
| holiday | 385 | +0.37 | +0.09 | -0.16 | 0.58 |
| peak 17-20h | 302 | +0.38 | +0.33 | +0.10 | 0.76 |

Gate: v1 passes; the `no-weekday` control fails (skill vs naive -0.19, MAE 562).

Other 8-week windows, same code:

| Window ending | MAE v1 | vs naive | vs Elia week-ahead | vs Elia day-ahead | Coverage |
|---|---|---|---|---|---|
| 2025-12-07 | 415 | +0.26 | -0.11 | -0.17 | 0.72 |
| 2026-06-30 | 317 | +0.32 | +0.15 | +0.01 | 0.67 |

Findings:

- v1 always beats naive by about 25-40 %; against Elia it depends on the window.
- The interval is too narrow outside the calibration period (coverage 0.67-0.76) and
  on holidays; the summer window would fail the coverage rule.
- More history helps: going from 4 to 10 years of training cut MAE on the last window by about 15 %.
- Dropping the last two hours of D-2 costs about 2 % MAE (282 to 289) and removes a train/serve gap.

Reproduce:

```
curl -o data/ods001.parquet \
  https://opendata.elia.be/api/explore/v2.1/catalog/datasets/ods001/exports/parquet
uv run gridcast backtest --out models/backtest/v1
uv run gridcast backtest --features no-weekday --out models/backtest/control
uv run gridcast gate --candidate models/backtest/v1
uv run gridcast gate --candidate models/backtest/control --champion models/backtest/v1
```
