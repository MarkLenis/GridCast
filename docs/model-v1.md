# Model v1

Day-ahead P10/P50/P90 under the [forecast contract](../README.md#forecast-contract):
issued 09:00 Brussels, load known up to the end of D-2 for target day D.

## Features

Built by `gridcast.domain.features.build_features`, the only feature code.

| Group | Features |
|---|---|
| Calendar | local 15-min slot, weekday, day of year, public holiday, bridge day, Christmas school holidays |
| Load | same slot on D-2 and D-7, mean of the same slot on D-7/14/21/28, daily mean of D-2 and D-7 |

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

Rolling origin over 8 weeks: retrain before each week, forecast its days one by one.
ods001 downloaded 2026-12-07; MAE in MW, skill = 1 - MAE / MAE of the benchmark.

Last 8 weeks (2026-10-12 to 2026-12-06):

| Slice | MAE v1 | vs naive | vs Elia week-ahead | vs Elia day-ahead | P10-P90 coverage |
|---|---|---|---|---|---|
| all | 282 | +0.40 | +0.30 | +0.10 | 0.78 |
| workday | 301 | +0.41 | +0.29 | +0.10 | 0.75 |
| weekend | 222 | +0.40 | +0.38 | +0.12 | 0.88 |
| holiday | 378 | +0.38 | +0.11 | -0.14 | 0.56 |
| peak 17-20h | 296 | +0.39 | +0.35 | +0.12 | 0.75 |

Gate: v1 passes; the `no-weekday` control fails (skill vs naive -0.21, MAE 570).

Other 8-week windows, same code:

| Window ending | MAE v1 | vs naive | vs Elia week-ahead | vs Elia day-ahead | Coverage |
|---|---|---|---|---|---|
| 2025-12-07 | 405 | +0.28 | -0.08 | -0.14 | 0.72 |
| 2026-06-30 | 313 | +0.32 | +0.16 | +0.02 | 0.66 |

Findings:

- v1 always beats naive by about 30-40 %; against Elia it depends on the window.
- The interval is too narrow outside the calibration period (coverage 0.66-0.78) and
  on holidays; the summer window would fail the coverage rule.
- More history helps: 4, 6, 8, 10 years gave MAE 331, 311, 299, 282 on the last window.

Reproduce:

```
curl -o data/ods001.parquet \
  https://opendata.elia.be/api/explore/v2.1/catalog/datasets/ods001/exports/parquet
uv run gridcast backtest --out models/backtest/v1
uv run gridcast backtest --features no-weekday --out models/backtest/control
uv run gridcast gate --candidate models/backtest/v1
uv run gridcast gate --candidate models/backtest/control --champion models/backtest/v1
```
