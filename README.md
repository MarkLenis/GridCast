# GridCast

Day-ahead load forecast for the Belgian grid (Elia open data), with P10/P50/P90
intervals, trained on Azure ML and served by FastAPI on AKS.

## Forecast contract

- Issued daily at 09:00 Europe/Brussels for every 15-minute interval of the next local day.
- Uses only observations before local midnight of the issue day, whenever the run starts.
- A local day has 96 intervals, 92 on the spring DST switch and 100 on the autumn one.
- Quantiles P10, P50, P90 in MW; all timestamps in UTC.

Defined in [`src/gridcast/domain/contract.py`](src/gridcast/domain/contract.py).

## Model

LightGBM per quantile on calendar and load-lag features, interval calibrated on held-out days.
Champion feature set `v1`; candidate `v1.1` adds calendar-aware reference days; candidate `v2`
adds day-ahead weather forecasts (temperature and more, national average of five points).
Features, gate rules, the year-long backtest and the improvement experiments: [`docs/model-v1.md`](docs/model-v1.md),
weather and v2: [`docs/model-v2.md`](docs/model-v2.md).
Step-by-step training with data checks and charts: [`notebooks/model_v1.ipynb`](notebooks/model_v1.ipynb),
[`notebooks/model_v2.ipynb`](notebooks/model_v2.ipynb) (`uv sync --group notebook`).

```
uv run gridcast backtest --history data/ods001.parquet --workers 4 --out models/backtest/v1
uv run gridcast gate --candidate models/backtest/v1 [--champion models/backtest/champion]
uv run gridcast train --history data/ods001.parquet --out models/candidate
uv run gridcast weather-history --out data/weather.parquet      # weather for v2, cached
uv run gridcast backtest --weather data/weather.parquet --features v2 --workers 4 --out models/backtest/v2
```

## Training in Azure ML

The `train` workflow snapshots the history into a data asset, runs the pipeline
backtest -> gate -> train in Azure ML and registers the model with `stage=challenger`
only if the gate passed. Details: [`azureml/README.md`](azureml/README.md).

```
uv run gridcast snapshot --out .data/history.parquet          # from PostgreSQL
uv run gridcast pipeline spec --history azureml:gridcast-history:<v> --environment azureml:gridcast-train:<v>
```

## Layout

```
src/gridcast/
  domain/     pure logic: contract, calendar, features, metrics (no I/O)
  sources/    HTTP clients for Elia and Open-Meteo
  data/       ingestion and validation
  storage/    PostgreSQL models, repositories, Alembic migrations
  modeling/   training, backtest, admission rules
  pipeline/   Azure ML steps, history snapshot, job spec and registry glue
  api/        FastAPI service
  cli.py      `gridcast <command>` entry point used everywhere
  settings.py GRIDCAST_* environment configuration
azureml/      Azure ML pipeline and job YAML
infra/        Bicep
k8s/          Kustomize manifests, Argo Rollouts canary, kind test
web/          public site: Astro + React islands + ECharts, SWA proxy function
tests/        pytest, no network
docs/         design notes and source findings
```

Dependencies point inward: `domain` imports nothing from the rest of the package.
Each stage adds its own subcommand to `cli.py` and its settings to `settings.py`.

## Development

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
GRIDCAST_TEST_DATABASE_URL=postgresql+psycopg://... uv run pytest --cov   # DB tests skip without it
uv run gridcast probe   # live check of Elia and Open-Meteo
```

## Daily cycle

Each step is idempotent; a missed or repeated run fills the gap and duplicates nothing.

```
gridcast db upgrade   # Alembic migrations
gridcast ingest       # Elia ods001 history (all of it into an empty DB) + ods002 today
gridcast weather      # archive today's Open-Meteo forecast (once per local day) and
                      # national day-ahead weather to tomorrow (first fetch kept, for v2)
gridcast naive        # naive baseline for tomorrow: same interval a week ago, P10/P90 from its errors
gridcast evaluate     # MAE, RMSE, pinball, P10-P90 coverage per day: ours and Elia's forecasts
gridcast report       # Markdown summary for the GitHub job page
gridcast watchdog     # exit 1 if tomorrow's forecast or weather, fresh data or today's steps are missing
```

Raw responses go to `GRIDCAST_RAW_STORE_URL` (Blob Storage in Azure) before validation;
a slice that fails the pandera checks stays there and never reaches PostgreSQL.

Workflows: `daily` runs at 06:15 UTC (full cycle), 10:30 UTC (after Elia's ods001
batch) and twice between 22:55 and 23:10 Brussels (ingest only, before ods002 drops
the day); `watchdog` runs at 12:00 UTC and opens an issue on failure. Both start on schedule once the repository
variable `DAILY_ENABLED=true` is set and need:

| Kind | Name | Purpose |
|---|---|---|
| secret | `GRIDCAST_DATABASE_URL` | `postgresql+psycopg://user:pass@host/db?sslmode=require` |
| variable | `GRIDCAST_RAW_STORE_URL` | Blob container URL; without it raw files are kept as run artifacts |
| variables | `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` | OIDC sign-in (Blob access) |

## API

`gridcast serve` runs FastAPI on port 8000 (`GRIDCAST_API_*` settings).

| Endpoint | Returns |
|---|---|
| `GET /v1/forecasts/{day}` | P10/P50/P90 per interval of a local day (`YYYY-MM-DD`, `today`, `tomorrow`), with `source`, `model_version`, `method`, `issued_at`, `degraded` |
| `GET /v1/forecasts/{day}/elia` | Elia's own forecast for the day (day-ahead, most recent or week-ahead), to compare with ours; 404 before Elia publishes it |
| `GET /v1/charging-windows/{day}?hours=3&count=3` | non-overlapping windows with the lowest (`best`) and highest (`peak`) expected load |
| `GET /v1/metrics/charging-windows?days=14&hours=3` | per series and day: measured load in the recommended window minus the best window (MW) and hit rate |
| `GET /v1/metrics/summary?days=28` | MAE, RMSE, coverage, pinball, skill vs naive and MAE by day type per series |
| `GET /v1/model` | served model version and training metadata |
| `GET /v1/history?days=7&resolution=15min` | measured load and every forecast series per step (`15min`, `hour`, `day` with daily peaks), and per day which of our forecasts is shown (live or backtest) with its MAE |
| `GET /v1/metrics/daily?days=28` | scores of every series per measured day |
| `GET /v1/runs?days=30` | workflow runs (daily, train, watchdog) with their steps, from `pipeline_runs` |
| `GET /v1/status` | load freshness, tomorrow's stored forecast, latest run per workflow, days without manual runs |
| `GET /v1/decisions` | gate verdicts, promotions and rollbacks, latest first |
| `GET /healthz`, `GET /readyz` | process alive; model loaded and passed a trial forecast |

`/v1/*` requires the `X-API-Key` header when `GRIDCAST_API_KEY` is set.
`gridcast openapi` prints the schema without a database.

Site snapshot: `gridcast site-export --out web/public/data [--model models/serving]` writes the
answers the site needs with the same functions as the routes, plus `index.json` (request to
file). With a model it computes tomorrow's forecast and stores it, like the API would.

Backtest days before the daily cycle started: `gridcast backtest-import --results
models/backtest/v2 --model-version v2` stores them as source `backtest` (never served,
scored by `evaluate`, marked as backtest on the site). The `train` workflow records its gate
verdict and outcome with `gridcast journal gate|run`; `gridcast journal decision` records a
promotion or rollback.

The service always answers and says how. Fallback chain for a forecast:

1. our model, stored by the daily cycle;
2. our model, computed from the database once the run's data cutoff has passed
   (stored only before the day starts);
3. an earlier model version stored for the day;
4. Elia's forecast for the day: day-ahead, most recent, else week-ahead;
5. naive baseline, stored or computed;
6. the last answer for that day kept in memory, when the database is down;
7. otherwise 503 with `Retry-After`.

Steps 3-6 set `degraded: true`. The model is baked into the image from `models/serving/`
(the `gridcast train` output); without it the API still serves steps 3-7 and `/readyz` is 503.

```
gridcast train --out models/serving
docker build --build-arg MODEL_VERSION=v1 -t gridcast .
docker run --rm -p 8000:8000 -e GRIDCAST_DATABASE_URL=... gridcast serve
```

`gridcast smoke <url> [--baseline <url>]` checks a running API as a client: health, the
served model against the one in the image, the forecast contract and, with a baseline,
that it answers no worse. The canary analysis and the `deploy` workflow run it.

## Kubernetes

AKS runs the API as an Argo Rollouts `Rollout` with two replicas. A new image, model or
secret goes to one canary pod first; a Job runs `gridcast smoke` against a canary-only
Service and compares with the stable pods; a failed check aborts the rollout. The `deploy`
workflow bakes the champion model from the Azure ML registry into the image, pushes it to
ACR and rolls it out; CI runs the same manifests in kind, including an aborted canary.
Details, measured resources and simplifications: [`k8s/README.md`](k8s/README.md).

## Site

`web/` is the public site, a static Astro build for Azure Static Web Apps (see `web/README.md`).
It reads the API through the SWA function in `web/api/` (the key stays server-side) and falls
back to the snapshot `gridcast site-export` writes, so it works while the cluster is off.

## Image

One image serves every role:

```
docker build -t gridcast .
docker run --rm gridcast probe
```
