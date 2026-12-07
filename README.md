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

## Layout

```
src/gridcast/
  domain/     pure logic: contract, calendar, features, metrics (no I/O)
  sources/    HTTP clients for Elia and Open-Meteo
  data/       ingestion and validation
  storage/    PostgreSQL models, repositories, Alembic migrations
  modeling/   training, backtest, admission rules
  api/        FastAPI service
  cli.py      `gridcast <command>` entry point used everywhere
  settings.py GRIDCAST_* environment configuration
azureml/      Azure ML pipeline and job YAML
infra/        Bicep
k8s/          Kustomize manifests
tests/        pytest, no network
docs/         design notes and source findings
```

`domain/`, `sources/` and `modeling/` exist so far; the rest arrive with later stages.
Dependencies point inward: `domain` imports nothing from the rest of the package.
Each stage adds its own subcommand to `cli.py` and its settings to `settings.py`.

## Development

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov
uv run gridcast probe   # live check of Elia and Open-Meteo
```

One image serves every role:

```
docker build -t gridcast .
docker run --rm gridcast probe
```
