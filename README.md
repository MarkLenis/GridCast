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
Features, gate rules and backtest results: [`docs/model-v1.md`](docs/model-v1.md).
Step-by-step training with data checks and charts: [`notebooks/model_v1.ipynb`](notebooks/model_v1.ipynb)
(`uv sync --group notebook`).

```
uv run gridcast backtest --history data/ods001.parquet --out models/backtest/v1
uv run gridcast gate --candidate models/backtest/v1 [--champion models/backtest/champion]
uv run gridcast train --history data/ods001.parquet --out models/candidate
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
k8s/          Kustomize manifests
tests/        pytest, no network
docs/         design notes and source findings
```

`api/` and the Kubernetes manifests arrive with later stages.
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
gridcast weather      # archive today's Open-Meteo forecast (once per local day)
gridcast naive        # naive baseline for tomorrow: same interval a week ago, P10/P90 from its errors
gridcast evaluate     # MAE, RMSE, pinball, P10-P90 coverage per day: ours and Elia's forecasts
gridcast report       # Markdown summary for the GitHub job page
gridcast watchdog     # exit 1 if tomorrow's forecast, fresh data or today's steps are missing
```

Raw responses go to `GRIDCAST_RAW_STORE_URL` (Blob Storage in Azure) before validation;
a slice that fails the pandera checks stays there and never reaches PostgreSQL.

Workflows: `daily` runs at 06:15 UTC (full cycle), 10:30 UTC (after Elia's ods001
batch) and 23:30 Brussels (ingest only, before ods002 drops the day); `watchdog` runs
at 12:00 UTC and opens an issue on failure. Both start on schedule once the repository
variable `DAILY_ENABLED=true` is set and need:

| Kind | Name | Purpose |
|---|---|---|
| secret | `GRIDCAST_DATABASE_URL` | `postgresql+psycopg://user:pass@host/db?sslmode=require` |
| variable | `GRIDCAST_RAW_STORE_URL` | Blob container URL; without it raw files are kept as run artifacts |
| variables | `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` | OIDC sign-in (Blob access, firewall) |
| variables | `AZURE_RESOURCE_GROUP`, `POSTGRES_SERVER` | optional: open the PostgreSQL firewall for the runner during the job |

One image serves every role:

```
docker build -t gridcast .
docker run --rm gridcast probe
```
