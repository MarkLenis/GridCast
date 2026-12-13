# Azure ML training

One pipeline job in the workspace `mlw-gridcast`, run weekly by the `train` workflow.
Every step runs a `gridcast` command in the training image, so the same run works on a laptop.

| Step | Command | Output |
|---|---|---|
| `backtest` | `gridcast pipeline backtest` | 52-week rolling-origin backtest, retrained every 4 weeks; MAE, skill and coverage per slice logged to MLflow |
| `gate` | `gridcast pipeline gate` | `gate.json`: promotion rules and the comparison with the reference model (below) |
| `train` | `gridcast pipeline train` | Final model on all history with its backtest evidence in `backtest/`; skipped if the gate rejected |

A rejected candidate is a normal outcome: the pipeline stays green, the workflow
reads `gate.json` and registers nothing.

## Assets

| Asset | Name | Version |
|---|---|---|
| Data | `gridcast-history` (`uri_file`, `grid_load` columns: `interval_start`, `load_mw`, Elia forecasts) | `<last complete day>-<content hash>`, so the same data is never registered twice |
| Environment | `gridcast-train`: the package image plus `azureml-mlflow` ([Dockerfile](Dockerfile)) | first 12 characters of the commit |
| Model | `gridcast` (`custom_model`), registered from the job output | auto-incremented |

Model tags: `stage=challenger`, `gate_kind`, `shadow`, `data`, `commit`, `job`, `compared_with`, `features`,
`trained_through`, `history_sha256`, backtest `mae`, `skill_naive`, `skill_elia_week_ahead`, `coverage`.

## What the candidate is compared with

The reference model is the newest `stage=champion` version, or the newest version while
nothing has been promoted. A backtest judges a training recipe (feature set and settings),
not frozen weights, so the gate picks the comparison by what changed:

| Kind | When | Compared with | MAE tolerance | Shadow before promotion |
|---|---|---|---|---|
| `first` | no reference model | absolute checks only | | none |
| `new_version` | other feature set (v1 -> v2) | reference feature set backtested on the same weeks and data | `GRIDCAST_GATE_MAE_TOLERANCE`, 1 % | required |
| `refresh` | same feature set, newer data | reference model's own admitted backtest, on common days | `GRIDCAST_GATE_REFRESH_MAE_TOLERANCE`, 5 % | none |

A refresh with fewer than `GRIDCAST_GATE_REFRESH_MIN_DAYS` (28) common days passes on the
absolute checks alone: rerunning the same recipe would only reproduce the candidate.
`gate_kind` and `shadow` become model tags; the shadow rules themselves belong to promotion.

The snapshot always has the database layout; `gridcast snapshot --source` converts a raw
ods001 export with `data.frames.load_frame`, the function ingestion uses, and
`modeling.history` reads both layouts through the same `FIELDS` map. With `--weather` the
snapshot also carries day-ahead weather per interval (`gridcast weather-history`), so one data
asset version pins both the load and the weather a weather feature set (`v2`) was trained on.

## The `train` workflow

Monday 11:00 UTC and on demand. Steps: weather history (Open-Meteo, past years cached between
runs; if it fails the snapshot has no weather and only weatherless sets can train) ->
snapshot (database or Elia export) -> data asset ->
training image and environment (once per commit) -> reference model -> job spec ->
pipeline run -> gate summary on the job page -> registration if the gate passed ->
`deploy` with the registered version (scheduled runs with `DEPLOY_ENABLED=true`, manual runs
with `deploy` checked), unless the gate requires a shadow period (`new_version`).

Needs, on top of the `daily` settings: GitHub environment `azure` (OIDC from any branch),
repository variable `TRAIN_ENABLED=true` for the schedule, and optionally `AZURE_ML_WORKSPACE`
(default `mlw-gridcast`). The managed identity is Contributor on the resource group and
AcrPush on the registry, which covers everything above.

**Dry run** (`dry_run: true`, or no `AZURE_CLIENT_ID` yet): writes the snapshot and the job
spec, creates nothing in Azure. With `source: elia` it needs no database either.

## Run by hand

```bash
# laptop, no Azure
uv run gridcast weather-history --out data/weather.parquet
uv run gridcast snapshot --source data/ods001.parquet --weather data/weather.parquet \
  --out .data/history.parquet
uv run gridcast pipeline backtest --history .data/history.parquet --features v2 --out .data/b
uv run gridcast pipeline gate --candidate .data/b --out .data/e
uv run gridcast pipeline train --history .data/history.parquet --evaluation .data/e --out .data/m

# Azure ML, newest data asset and environment
az ml job create --file azureml/pipeline.yml --resource-group rg-gridcast --workspace-name mlw-gridcast
```
