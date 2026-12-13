<div align="center">

<h1>GridCast</h1>

<p>
  Day-ahead load forecasting for the Belgian grid (Elia) — calibrated <code>P10/P50/P90</code> quantiles and EV charging windows.
</p>

<p>
  <a href="https://github.com/MarkLenis/GridCast/actions/workflows/ci.yml"><img src="https://github.com/MarkLenis/GridCast/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <a href="https://github.com/MarkLenis/GridCast/actions/workflows/web.yml"><img src="https://github.com/MarkLenis/GridCast/actions/workflows/web.yml/badge.svg" alt="Web status"></a>
</p>

<p>
  <code>Python 3.12</code> &middot; <code>LightGBM</code> &middot; <code>FastAPI</code> &middot; <code>Azure ML</code> &middot; <code>PostgreSQL</code> &middot; <code>Astro + ECharts</code>
</p>

<p>
  <a href="#architecture">Architecture</a> &middot;
  <a href="#forecast-contract">Forecast Contract</a> &middot;
  <a href="#benchmarks">Benchmarks</a> &middot;
  <a href="#api">API</a> &middot;
  <a href="#workflows">Workflows</a> &middot;
  <a href="#quick-start">Quick Start</a>
</p>

</div>

---

Belgian TSO Elia publishes its official day-ahead forecast at **18:00 Brussels**, nine hours after EV fleet operators plan next-day charging. GridCast issues calibrated 15-minute forecasts at **09:00 Brussels**, serves lowest-load charging windows via FastAPI with a 7-step fallback chain, evaluates yesterday's error daily against measured load, and retrains through a gated Azure ML pipeline.

## Architecture

```mermaid
flowchart LR
    ELIA["Elia Open Data\n(ods001 & ods002)"] --> DAILY["GitHub Actions · daily.yml\nIngest · Weather · Naive · Evaluate"]
    METEO["Open-Meteo\n(Forecast, Previous Runs & ERA5)"] --> DAILY
    METEO --> TRAIN["GitHub Actions · train.yml\nWeekly / triggered AML pipeline"]
    DAILY --> BLOB["Azure Blob Storage\nRaw slices"]
    DAILY --> PG["Azure PostgreSQL\nLoad · Weather · Forecasts · Scores · Decisions"]
    DAILY --> WD["watchdog.yml\nFreshness check"]
    DAILY --> SITE["site.yml\nSnapshot & deploy"]
    PG --> TRAIN
    TRAIN --> AML["Azure ML\nbacktest -> gate -> train -> Registry"]
    AML --> DEPLOY["GitHub Actions · deploy.yml\nImage build & push to ACR"]
    DEPLOY --> API["FastAPI on AKS · gridcast serve\n(Argo Rollouts canary)"]
    AML --> SITE
    PG --> API
    PG --> SITE
    SITE --> WEB["Storage static website\nAstro UI + daily snapshot"]
```

One CLI package (`gridcast`) and one multi-stage [`Dockerfile`](Dockerfile) power every stage. Pure domain logic in [`src/gridcast/domain/`](src/gridcast/domain/) has zero I/O, and shared state lives in PostgreSQL and Blob Storage so daily ingestion, scoring, training, and the static snapshot site keep running even when AKS is stopped.

## Forecast contract

Enforced by [`src/gridcast/domain/contract.py`](src/gridcast/domain/contract.py) and [`src/gridcast/domain/features.py`](src/gridcast/domain/features.py):

- **09:00 Europe/Brussels** daily issue for every 15-minute interval of local day `D`.
- **Strict data cutoff:** uses only observations before issue-day midnight (`D-2` load only before `22:00` local to avoid `ods001`/`ods002` lag mismatches), regardless of when a run starts.
- **DST-safe days:** **96** intervals normally, **92** on spring switch, **100** on autumn switch.
- **Ordered quantiles:** `P10 ≤ P50 ≤ P90` in MW; all timestamps stored and exchanged in **UTC**.

## Benchmarks

Three deterministic LightGBM quantile models (`P10`, `P50`, `P90`) trained on 10 years of Elia history with split-conformal calibration over the final 28 training days.

**52-week rolling-origin backtest (`2025-12-08` to `2026-12-06`, 364 days, retrained every 4 weeks):**

| Model | Features | All MAE | vs. Naive | vs. Elia Week | vs. Elia Day | Christmas | Cov. | Gate |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `v1` | Calendar + load lags | 297 MW | +0.36 | — | — | 480 MW | 0.79 | Pass |
| `v1.1` | + calendar ref days, `D-3` | 294 MW | +0.36 | +0.15 | +0.04 | 472 MW | 0.79 | Pass |
| **`v2`** | **+ day-ahead temp (ERA5 + `previous_day2`)** | **245 MW** | **+0.47** | **+0.29** | **+0.20** | **246 MW** | **0.80** | **Pass** |
| `no-weekday` | Control (no weekday / weekly lags) | 539 MW | -0.17 | — | — | — | — | **Fail** |

Promotion gate (`gridcast gate`) checks contract/range sanity (`3,000–20,000 MW`), positive skill vs. naive, `0.70–0.90` coverage, and ≤1% MAE regression for `new_version` (≤5% for `refresh`) across ≥28 common days.
Deep dives: [`docs/model-v1.md`](docs/model-v1.md) · [`docs/model-v2.md`](docs/model-v2.md) · [`notebooks/model_v1.ipynb`](notebooks/model_v1.ipynb) · [`notebooks/model_v2.ipynb`](notebooks/model_v2.ipynb) · [`azureml/README.md`](azureml/README.md).

## API

`gridcast serve` runs FastAPI on `:8000` (`X-API-Key` required on `/v1/*` when `GRIDCAST_API_KEY` is set; OpenAPI schema via `gridcast openapi`).

**Versioning:** the API follows semver (`version` in `pyproject.toml`, currently `1.0.0`): every response carries `X-API-Version`, `/v1/model` returns `api_version` next to the model `version`, a pull request that changes the OpenAPI contract without a version bump fails `web.yml`, and `release.yml` tags each new version as a GitHub release `vX.Y.Z`. Deploy images are tagged `<api>-<commit>-m<model>`, e.g. `1.0.0-0123456789ab-m3`. Breaking changes go under a new path prefix (`/v2`).

| Endpoint | Returns |
| --- | --- |
| `GET /v1/forecasts/{day}` | `P10/P50/P90` intervals for `YYYY-MM-DD`, `today`, or `tomorrow` (`source`, `model_version`, `method`, `issued_at`, `degraded`) |
| `GET /v1/forecasts/{day}/elia` | Elia's own forecast (`day_ahead`, `most_recent`, or `week_ahead`) for comparison (`404` before publication) |
| `GET /v1/charging-windows/{day}?hours=3&count=3` | Non-overlapping lowest-load (`best`) and highest-load (`peak`) EV windows |
| `GET /v1/metrics/charging-windows?days=14&hours=3` | Realized MW excess over optimal window and hit rate per series |
| `GET /v1/metrics/summary?days=28` | MAE, RMSE, coverage, pinball, skill vs. naive, and MAE by day type |
| `GET /v1/metrics/daily?days=28` | Per-day scores across measured days and forecast series |
| `GET /v1/history?days=7&resolution=15min` | Measured load and all forecast series (`15min`, `hour`, or `day` peaks), live vs. backtest |
| `GET /v1/model` | Serving model version, API version, training metadata, and readiness status |
| `GET /v1/status` | Load freshness, tomorrow's forecast, latest workflow runs, unattended days |
| `GET /v1/runs?days=30` | Execution logs from `pipeline_runs` (`daily`, `train`, `watchdog`) |
| `GET /v1/decisions` | Chronological gate verdicts, promotions, and rollbacks |
| `GET /healthz`, `GET /readyz` | Process liveness; readiness (`503` without a valid baked model in `models/serving/`) |

**7-step fallback chain** ([`src/gridcast/api/chain.py`](src/gridcast/api/chain.py)): `1` stored model → `2` live inference from PostgreSQL → `3` earlier stored model → `4` Elia forecast → `5` naive baseline → `6` in-memory cache → `7` HTTP `503` with `Retry-After` (steps `3–6` set `degraded: true`).

## Kubernetes

AKS runs the API as an Argo Rollouts `Rollout` with two replicas behind a LoadBalancer Service (plain HTTP, a documented simplification). A new image, model or secret goes to one canary pod first; a Job runs `gridcast smoke` against a canary-only Service and compares it with the stable pods (served model, forecast contract, no worse answer), and a failed check aborts the rollout. The same manifests run in kind in CI, including an aborted canary. Details, measured requests/limits and the Azure ML fallback: [`k8s/README.md`](k8s/README.md).

## Workflows

| Workflow | Trigger / Schedule | Purpose |
| --- | --- | --- |
| [`ci.yml`](.github/workflows/ci.yml) | PRs & `main` | `ruff`, `mypy --strict`, `pytest --cov` (≥85% w/ PostgreSQL 16), image smoke tests, Bicep lint/build, kubeconform + kind canary end-to-end |
| [`web.yml`](.github/workflows/web.yml) | `web/` & `api/` | OpenAPI → TypeScript sync check, Vitest, Astro build, Playwright desktop & `375 px` tests |
| [`daily.yml`](.github/workflows/daily.yml) | `06:15`/`10:30` UTC; `22:55`/`23:10` Brussels | Alembic migrate (waits up to 10 min for PostgreSQL), idempotent `ods001`/`ods002` ingest + Blob archival + Pandera validation, weather, naive, evaluate, triggers `site.yml` |
| [`watchdog.yml`](.github/workflows/watchdog.yml) | `12:00` UTC daily | Verifies fresh load, tomorrow's forecast/weather, and daily completion; opens/updates `watchdog` issue on failure |
| [`train.yml`](.github/workflows/train.yml) | Monday `11:00` UTC & manual | Weather history, `gridcast-history` data asset, `gridcast-train` env/image, AML `backtest -> gate -> train`, registers `stage=challenger` on pass, then calls `deploy.yml` with that model (unless the gate asks for a shadow period) |
| [`site.yml`](.github/workflows/site.yml) | After `daily` & `web/` pushes | Exports snapshot via `gridcast site-export`, builds `web/`, uploads it to the storage static website |
| [`deploy.yml`](.github/workflows/deploy.yml) | After green `ci` on `main`, after `train` registers a model & manual | Given model, else champion (else the newest image's) baked into the image `<api>-<commit>-m<model>`, push to ACR, migrate, canary rollout on AKS, external check; a stopped AKS is started for train and manual deploys and stopped again afterwards |
| [`release.yml`](.github/workflows/release.yml) | After green `ci` on `main` | Tags a new API version as GitHub release `vX.Y.Z` |

**Public site (`web/`):** Astro + React + ECharts dashboard served from the storage account's static website (`/` Home, `/forecast`, `/charging`, `/quality`, `/model`, `/system`), showing the daily `site-export` snapshot; the `/api` proxy in `web/api/` needs Static Web Apps, which this subscription's regions do not offer ([`web/README.md`](web/README.md)).

<details>
<summary>GitHub Actions configuration & manual Azure ML / journal commands</summary>

Set repository variables `DAILY_ENABLED=true`, `TRAIN_ENABLED=true`, `SITE_ENABLED=true`, `DEPLOY_ENABLED=true` with the `azure` GitHub environment (OIDC auth):

- **Secrets:** `GRIDCAST_DATABASE_URL`, `GRIDCAST_API_KEY` (optional, for `/v1/*`)
- **Variables:** `GRIDCAST_RAW_STORE_URL`, `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_ML_WORKSPACE`, `AZURE_STORAGE_ACCOUNT`, `AKS_CLUSTER`

```bash
uv run gridcast snapshot --out .data/history.parquet
uv run gridcast pipeline spec --history azureml:gridcast-history:<v> --environment azureml:gridcast-train:<v>
uv run gridcast backtest-import --results models/backtest/v2 --model-version v2
uv run gridcast journal gate --evaluation .data/e --model-version <v>
uv run gridcast journal decision --kind promote --model-version <v> --reason "7-day shadow passed"
```

</details>

## Quick Start

Requires Python 3.12 and [`uv`](https://docs.astral.sh/uv/) (plus Node 22 for `web/` and Docker for images).

```bash
# Install, lint, type-check, test, and probe live data sources
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov                    # set GRIDCAST_TEST_DATABASE_URL for PostgreSQL tests
uv run gridcast probe

# Backtest, gate, and train v2 locally
mkdir -p data
curl -fsSL -o data/ods001.parquet \
  https://opendata.elia.be/api/explore/v2.1/catalog/datasets/ods001/exports/parquet
uv run gridcast weather-history --out data/weather.parquet
uv run gridcast backtest --history data/ods001.parquet --features v1.1 --workers 4 --out models/backtest/v1.1
uv run gridcast backtest --history data/ods001.parquet --weather data/weather.parquet --features v2 --workers 4 --out models/backtest/v2
uv run gridcast gate --candidate models/backtest/v2 --champion models/backtest/v1.1
uv run gridcast train --history data/ods001.parquet --weather data/weather.parquet --features v2 --out models/serving

# Build and run the single container image
docker build --build-arg MODEL_VERSION=v2 -t gridcast .
docker run --rm -p 8000:8000 -e GRIDCAST_DATABASE_URL=postgresql+psycopg://... gridcast serve

# Preview the public site locally with synthetic data (no database needed)
cd web && npm ci && uv run python scripts/sample_snapshot.py --out public/data && npm run dev
```

<details>
<summary>CLI reference (<code>gridcast &lt;command&gt;</code>)</summary>

| Group | Commands |
| --- | --- |
| **Diagnostics & DB** | `probe` · `db upgrade` / `downgrade` |
| **Daily cycle** | `ingest` · `weather` · `naive` · `evaluate` · `report` · `watchdog` |
| **Modeling** | `weather-history` · `backtest` · `gate` · `train` · `backtest-import` |
| **Azure ML & Journal** | `snapshot` · `pipeline` (`backtest` / `gate` / `train` / `spec` / `reference` / `tags` / `summary`) · `journal` (`gate` / `decision` / `run`) |
| **Serving & Site** | `serve` · `smoke` · `site-export` · `openapi` |

</details>

## Layout & Docs

```text
src/gridcast/     domain/ (pure), sources/, data/, storage/, modeling/, pipeline/, api/, cli.py, settings.py
azureml/          Azure ML pipeline YAML, components, training Dockerfile & environment
infra/            Modular Bicep IaC (Switzerland North; AKS optional)
k8s/              Kustomize manifests: Argo Rollouts canary, smoke analysis, kind end-to-end test
web/              Astro + React + ECharts dashboard & SWA Python proxy
notebooks/        Executed walkthrough notebooks (model_v1.ipynb, model_v2.ipynb)
docs/             model-v1.md, model-v2.md, data-sources.md
tests/            Offline pytest suite (mocked fixtures + optional PostgreSQL integration)
```

Kubernetes details live in [`k8s/README.md`](k8s/README.md); Azure infrastructure details and cost sizing live in [`infra/README.md`](infra/README.md), and source probe notes in [`docs/data-sources.md`](docs/data-sources.md).

**Data:** [Elia Open Data](https://opendata.elia.be/) (`ods001`, `ods002`, Elia Open Data Licence) and [Open-Meteo](https://open-meteo.com/) (Forecast, Previous Runs & ERA5 Archive APIs).
