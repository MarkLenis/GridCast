<div align="center">

<h1>GridCast</h1>

<p>
  <strong>Automated day-ahead electricity load forecasting for Belgium's Elia transmission grid</strong><br>
  Calibrated <code>P10 / P50 / P90</code> quantile intervals and EV fleet charging windows — trained in Azure ML, served by FastAPI, and continuously verified against reality.
</p>

<p>
  <a href="https://github.com/MarkLenis/GridCast/actions/workflows/ci.yml"><img src="https://github.com/MarkLenis/GridCast/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <a href="https://github.com/MarkLenis/GridCast/actions/workflows/web.yml"><img src="https://github.com/MarkLenis/GridCast/actions/workflows/web.yml/badge.svg" alt="Web status"></a>
  <img src="https://img.shields.io/badge/Python-3.12-416180?style=flat-square&logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/Model-LightGBM-416180?style=flat-square" alt="LightGBM">
  <img src="https://img.shields.io/badge/API-FastAPI-416180?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/MLOps-Azure_ML-416180?style=flat-square" alt="Azure ML">
  <img src="https://img.shields.io/badge/Site-Astro_%2B_ECharts-416180?style=flat-square" alt="Astro + ECharts">
  <img src="https://img.shields.io/badge/Coverage-%E2%89%A585%25-236b54?style=flat-square" alt="Coverage >= 85%">
</p>

<p>
  <a href="#why-gridcast">Why GridCast</a> &nbsp;&middot;&nbsp;
  <a href="#architecture">Architecture</a> &nbsp;&middot;&nbsp;
  <a href="#forecast-contract">Forecast Contract</a> &nbsp;&middot;&nbsp;
  <a href="#model-performance">Model Performance</a> &nbsp;&middot;&nbsp;
  <a href="#api--fallback-chain">API &amp; Fallbacks</a> &nbsp;&middot;&nbsp;
  <a href="#automated-mlops-workflows">Workflows</a> &nbsp;&middot;&nbsp;
  <a href="#public-observatory-web">Web Observatory</a> &nbsp;&middot;&nbsp;
  <a href="#quick-start">Quick Start</a>
</p>

</div>

---

## Why GridCast?

EV fleet operators plan next-day charging schedules in the morning, but Belgian TSO **Elia** publishes its official day-ahead forecast (`dayaheadforecast`) at **18:00 Europe/Brussels** — nine hours too late. At **09:00**, only Elia's coarser week-ahead forecast is available.

GridCast is an autonomous MLOps system built to close that nine-hour gap: every morning it ingests and validates new grid data, publishes 15-minute quantile load forecasts and lowest-load charging windows, scores past predictions once measured load arrives, runs gated retraining pipelines in Azure ML, and logs every lifecycle decision alongside the numbers that justified it.

- **20% lower error than Elia day-ahead (`v2`)** — 245 MW MAE (`+0.47` skill vs. naive, `+0.29` vs. Elia week-ahead, `+0.20` vs. Elia day-ahead, `0.80` P10–P90 coverage) across a 52-week rolling-origin backtest, issued 9 hours earlier.
- **Leakage-free by construction** — one pure [`build_features()`](src/gridcast/domain/features.py) function is shared across training, backtesting, daily cycles, and live API serving, enforcing strict pre-cutoff data slices across 92/96/100-interval DST boundaries.
- **Always-on 7-step fallback chain** — every API response declares its `source`, `model_version`, `method`, and `degraded` state, stepping down from stored model to live inference, earlier models, Elia, naive baseline, in-memory cache, or an honest `503`.
- **Single package, single image, three independent planes** — `gridcast <command>` runs identical code locally, in GitHub Actions, inside Azure ML jobs, and in FastAPI containers; managed PostgreSQL retains full history even when compute clusters are stopped.
- **Self-aborting canary on AKS** — Argo Rollouts sends each new image, model or secret to one canary pod; a Job runs `gridcast smoke` against a canary-only Service and compares it with the stable pods, and a failed check rolls back. The same manifests run in kind in CI, including an aborted canary.
- **Public web observatory** — static Astro + React + ECharts dashboard (`web/`) deployed to Azure Static Web Apps with a server-side API proxy and daily JSON snapshot fallback.

---

## Architecture

Three independent operational planes share a single external PostgreSQL state store and Blob archive, so stopping or failing one plane never halts the others.

```mermaid
flowchart LR
    subgraph Sources["External Data Sources"]
        ELIA["Elia Open Data\n(ods001 & ods002)"]
        METEO["Open-Meteo\n(Forecast, Previous Runs & ERA5)"]
    end

    subgraph Orchestration["Orchestration Plane · GitHub Actions (OIDC)"]
        DAILY["daily.yml\nIngest · Weather · Naive · Evaluate"]
        WATCHDOG["watchdog.yml\nFreshness & completeness check"]
        TRAIN["train.yml\nWeekly / triggered AML pipeline"]
        SITE["site.yml\nSnapshot export & SWA deploy"]
        DEPLOY["deploy.yml\nImage build & canary rollout"]
    end

    subgraph State["Shared State · Azure"]
        BLOB["Azure Blob Storage\nImmutable raw slices"]
        PG["PostgreSQL Flexible Server\nLoad · Weather · Forecasts · Scores · Decisions"]
    end

    subgraph ML["Training Plane · Azure ML"]
        ASSET["gridcast-history\nVersioned Data Asset"]
        PIPE["Pipeline Job\nbacktest -> gate -> train"]
        REG["Model Registry\nstage=challenger / champion"]
    end

    subgraph Serving["Serving & Web Plane"]
        API["FastAPI on AKS\n(gridcast serve · Argo Rollouts canary)"]
        SWA["Azure Static Web Apps\nAstro UI + /api proxy + static snapshot"]
    end

    ELIA --> DAILY
    METEO --> DAILY
    METEO --> TRAIN
    DAILY --> BLOB
    DAILY --> PG
    DAILY --> WATCHDOG
    DAILY --> SITE
    PG --> TRAIN
    TRAIN --> ASSET --> PIPE --> REG
    REG --> DEPLOY --> API
    REG --> SITE
    PG --> API
    PG --> SITE
    API <--> SWA
    SITE --> SWA
```

### Failure Isolation & Design Choices

| Plane / Dependency | If unavailable or stopped | What continues unaffected |
| --- | --- | --- |
| **API / AKS Cluster** | HTTP live serving pauses | Daily ingestion, weather archival, evaluation, retraining, decision journal, and snapshot site |
| **Azure ML Workspace** | Weekly retraining and new model downloads pause | Daily cycle and API continue serving the active champion model; `deploy` reuses the model of the newest image |
| **GitHub Actions** | Scheduled cycle slips | Watchdog opens/updates a GitHub issue; API computes on demand or uses fallback chain; next run backfills gaps |
| **PostgreSQL** | New writes and live compute pause | API serves its in-memory forecast cache marked `degraded: true`, else `503` with `Retry-After` |

GridCast keeps dependencies pointing inward: [`src/gridcast/domain/`](src/gridcast/domain/) contains pure domain logic with zero I/O or cloud SDK imports, and one CLI package (`gridcast`) + one multi-stage [`Dockerfile`](Dockerfile) power every stage without Airflow, Kubeflow, feature stores, or Helm overhead.

---

## Forecast contract

Defined and enforced in [`src/gridcast/domain/contract.py`](src/gridcast/domain/contract.py):

- **Issue schedule:** issued daily at **09:00 Europe/Brussels** for every 15-minute interval of the next local day `D`.
- **Strict data cutoff:** uses only observations strictly before local midnight of issue day `D-1` (and `D-2` load only before `22:00` local to eliminate `ods001`/`ods002` publication-lag mismatch), whenever the run actually starts.
- **DST-aware day lengths:** **96** intervals on standard days, **92** on the spring DST transition, and **100** on the autumn transition.
- **Quantile outputs:** ordered `P10 ≤ P50 ≤ P90` in MW; all timestamps stored and exchanged in **UTC**.

---

## Model Performance

GridCast trains three deterministic single-threaded LightGBM quantile boosters (`P10`, `P50`, `P90`, 400 rounds, 10 years of Elia history) calibrated via **split conformal** adjustment over the final 28 held-out training days so the `P10–P90` interval targets 80% empirical coverage.

### Feature Progression

| Set | Features | Purpose |
| --- | --- | --- |
| `v1` | Calendar (`slot`, `weekday`, `day_of_year`, Belgian holidays, bridge days, Christmas school break) + local-time load lags (`D-2` pre-22:00, `D-7`, 4-week same-weekday mean, `D-2`/`D-7` daily levels) | Champion baseline |
| `v1.1` | Adds `D-3` (latest complete day) and calendar-aware reference days (4 prior non-holiday matching weekdays, or ordinary Sundays on holidays) | Holiday & post-holiday recovery |
| `v2` | Adds population-weighted 5-city Belgian day-ahead temperature (`temperature`, `temp_mean`, `temp_mean_d1`, `temp_ref_delta`, `temp_d7_delta`) trained with 10y ERA5 and backtested/served on honest Open-Meteo `previous_day2` forecasts | Cold snaps, seasonal shifts & midday weather |
| `no-weekday` | Drops weekday and weekly lags | Negative control required to fail the gate |

### 52-Week Rolling-Origin Backtest (`2025-12-08` to `2026-12-06`, 364 days)

Retrained every 4 weeks on data strictly known at each block's start; exact results from [`docs/model-v1.md`](docs/model-v1.md) and [`docs/model-v2.md`](docs/model-v2.md):

| Model | All MAE | Skill vs. Naive | vs. Elia Week-Ahead | vs. Elia Day-Ahead | Christmas MAE | Peak 17–20h | P10–P90 Cov. | Gate |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `v1` (baseline) | 297 MW | +0.36 | — | — | 480 MW | 306 MW | 0.79 | Pass |
| `v1.1` (calendar refs) | 294 MW | +0.36 | +0.15 | +0.04 | 472 MW | 308 MW | 0.79 | Pass |
| **`v2` (weather)** | **245 MW** (`-16.5%`) | **+0.47** | **+0.29** | **+0.20** | **246 MW** (`-47.9%`) | **252 MW** | **0.80** | **Pass** |
| `no-weekday` (control) | 539 MW | -0.17 | — | — | — | — | — | **Fail** |

> [!NOTE]
> Elia's `dayaheadforecast` is published at **18:00 Brussels** — giving it a 9-hour information advantage over GridCast's **09:00** forecast. Even with that handicap, `v2` cuts MAE by **20%** against Elia day-ahead overall and by **47.9%** vs. `v1.1` over the Christmas break.

### Automated Promotion Gate (`gridcast gate`)

A candidate model only reaches Azure ML registration (`stage=challenger`) if all four checks pass in [`src/gridcast/modeling/gate.py`](src/gridcast/modeling/gate.py):

1. `sane_output` — every day matches the 92/96/100 contract, has zero gaps, satisfies `P10 ≤ P50 ≤ P90`, and stays within `3,000–20,000 MW`.
2. `beats_naive` — skill score vs. the week-ago naive baseline is strictly positive.
3. `calibrated_interval` — `P10–P90` coverage falls within `0.70–0.90` (`GRIDCAST_GATE_COVERAGE_MIN` / `MAX`).
4. `not_worse_than_champion` — MAE on common days does not exceed the champion by more than **1%** for a new feature set (`new_version`, shadow period required) or **5%** for a scheduled data refresh (`refresh`), across at least 28 common days.

---

## API & Fallback Chain

`gridcast serve` exposes a typed FastAPI service on port `8000` (optionally protected on `/v1/*` via `X-API-Key` when `GRIDCAST_API_KEY` is set; export schema anytime with `gridcast openapi`). `gridcast smoke <url> [--baseline <url>]` checks a running API as a client: health, the served model against the one in the image, the forecast contract and, with a baseline, that it answers no worse.

| Group | Endpoint | Purpose |
| --- | --- | --- |
| **Forecasts & EV** | `GET /v1/forecasts/{day}` | `P10/P50/P90` intervals for `YYYY-MM-DD`, `today`, or `tomorrow`, with `source`, `model_version`, `method`, `issued_at`, `degraded` |
| | `GET /v1/forecasts/{day}/elia` | Elia's own forecast (`day_ahead`, `most_recent`, or `week_ahead`) for side-by-side comparison (`404` before publication) |
| | `GET /v1/charging-windows/{day}?hours=3&count=3` | Non-overlapping lowest-load (`best`) and highest-load (`peak`) EV charging windows |
| **Quality & History** | `GET /v1/history?days=7&resolution=15min` | Measured load and all forecast series (`15min`, `hour`, or `day` peaks), distinguishing live vs. backtest forecasts |
| | `GET /v1/metrics/summary?days=28` | MAE, RMSE, P10–P90 coverage, pinball loss, skill vs. naive, and MAE by day type across all series |
| | `GET /v1/metrics/daily?days=28` | Per-day scores across every measured day and forecast series |
| | `GET /v1/metrics/charging-windows?days=14&hours=3` | Realized MW excess over optimal window and hit rate per series |
| **Operations** | `GET /v1/model` | Baked serving model version, training metadata, and readiness status |
| | `GET /v1/status` | Load freshness, tomorrow's stored forecast, latest workflow runs, and unattended operating days |
| | `GET /v1/runs?days=30` | Daily, training, and watchdog workflow execution logs from `pipeline_runs` |
| | `GET /v1/decisions` | Chronological gate verdicts, promotions, and rollbacks with supporting numbers |
| **Probes** | `GET /healthz`, `GET /readyz` | Process liveness; readiness (`503` if no model is loaded or trial forecast fails) |

```bash
curl -s -H "X-API-Key: $GRIDCAST_API_KEY" \
  "http://localhost:8000/v1/charging-windows/tomorrow?hours=3&count=3" | jq .
```

### 7-Step Forecast Fallback Chain

Implemented in [`src/gridcast/api/chain.py`](src/gridcast/api/chain.py) — the API never fabricates numbers:

1. **Stored model forecast** — persisted for `{day}` by the daily cycle.
2. **On-the-fly model inference** — computed from PostgreSQL once the run's data cutoff has passed (persisted if the target day hasn't started yet).
3. **Prior model version** — earlier model forecast already stored for `{day}` *(sets `degraded: true`)*.
4. **Elia forecast** — Elia's `day_ahead`, `most_recent`, or `week_ahead` series *(sets `degraded: true`)*.
5. **Naive baseline** — same interval 1 week (or 2 weeks) earlier, stored or computed *(sets `degraded: true`)*.
6. **In-memory cache** — last served answer for `{day}` if PostgreSQL is unreachable *(sets `degraded: true`)*.
7. **Honest refusal** — HTTP `503` with a `Retry-After` header.

> [!TIP]
> Bake a trained model into `models/serving/` before `docker build` so the pod is immediately ready for step 2 and `/readyz` returns `200`. Without a baked model, the API still serves steps 3–7 while reporting `503` on `/readyz`.

---

## Automated MLOps Workflows

Seven GitHub Actions workflows in [`.github/workflows/`](.github/workflows/) automate testing, data ingestion, monitoring, Azure ML retraining, and web delivery using passwordless **Azure OIDC** authentication.

| Workflow | Trigger / Schedule | Responsibilities |
| --- | --- | --- |
| [`ci.yml`](.github/workflows/ci.yml) | PRs & pushes to `main` | `ruff` lint & format, `mypy --strict`, `pytest --cov` (≥ 85% against PostgreSQL 16), runtime & AML image smoke tests, Bicep lint & build, kubeconform and a kind canary end-to-end (promoted and aborted rollouts) |
| [`web.yml`](.github/workflows/web.yml) | Changes to `web/` or `api/` | OpenAPI → TypeScript type drift check, Vitest unit suite, Astro build, Playwright desktop & mobile (`375 px`) E2E tests |
| [`daily.yml`](.github/workflows/daily.yml) | `06:15` & `10:30` UTC; `22:55`/`23:10` Brussels | Alembic migrations, idempotent Elia `ods001`/`ods002` ingest + raw Blob archival + Pandera validation, Open-Meteo weather archival, naive baseline, daily evaluation, triggers `site.yml` |
| [`watchdog.yml`](.github/workflows/watchdog.yml) | `12:00` UTC daily | Asserts fresh load, tomorrow's forecast & weather, and today's cycle completion; opens or comments on a `watchdog` GitHub issue on failure |
| [`train.yml`](.github/workflows/train.yml) | Monday `11:00` UTC & manual | Fetches weather history, creates versioned `gridcast-history` data asset, builds `gridcast-train` env/image per commit, runs `backtest -> gate -> train` on Azure ML, registers `stage=challenger` on pass, journals results |
| [`site.yml`](.github/workflows/site.yml) | After full `daily` & `web/` pushes | Downloads champion model, runs `gridcast site-export`, builds `web/`, configures SWA proxy settings, deploys to Azure Static Web Apps |
| [`deploy.yml`](.github/workflows/deploy.yml) | After green `ci` on `main` & manual | Bakes the champion model (else the newest image's) into the image, pushes to ACR, migrates, rolls out on AKS through the Argo Rollouts canary, checks the public address; only pushes the image while AKS is stopped |

<details>
<summary>GitHub Actions secrets, variables, and operational commands</summary>

Scheduled automation activates once repository variables `DAILY_ENABLED=true`, `TRAIN_ENABLED=true`, `SITE_ENABLED=true`, and `DEPLOY_ENABLED=true` are set alongside the `azure` GitHub environment:

| Kind | Name | Purpose |
| --- | --- | --- |
| Secret | `GRIDCAST_DATABASE_URL` | `postgresql+psycopg://user:pass@host/db?sslmode=require` |
| Secret | `GRIDCAST_API_KEY` | Optional `X-API-Key` shared with the SWA `/api` proxy |
| Variable | `GRIDCAST_RAW_STORE_URL` | Blob container URL (defaults to `.data/raw` artifact storage if unset) |
| Variables | `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP` | Federated OIDC sign-in & target resource group |
| Variables | `AZURE_ML_WORKSPACE`, `AZURE_STATIC_SITE`, `AKS_CLUSTER`, `GRIDCAST_SITE_API_URL` | Optional overrides (`mlw-gridcast`, `swa-gridcast`, `aks-gridcast`, and live AKS endpoint URL) |

Useful manual & operational commands:

```bash
# Snapshot PostgreSQL (or raw ods001 Parquet + weather) and emit a pinned Azure ML job spec
uv run gridcast snapshot --out .data/history.parquet
uv run gridcast pipeline spec --history azureml:gridcast-history:<v> --environment azureml:gridcast-train:<v>

# Import historical backtest forecasts into the database (stored as source='backtest', never served)
uv run gridcast backtest-import --results models/backtest/v2 --model-version v2

# Record promotion / rollback decisions in the PostgreSQL decision journal
uv run gridcast journal gate --evaluation .data/e --model-version <v>
uv run gridcast journal decision --kind promote --model-version <v> --reason "7-day shadow passed"
```

</details>

---

## Public Observatory (`web/`)

[`web/`](web/) is a static **Astro + React islands + ECharts** web application hosted on **Azure Static Web Apps** (see [`web/README.md`](web/README.md)), exposing six views: **Home** (`/`), **Forecast** (`/forecast`), **Charging** (`/charging`), **Quality** (`/quality`), **Model** (`/model`), and **System** (`/system`).

- **Live + Snapshot dual mode:** When `/api/healthz` answers within 2 seconds, requests flow through the Python SWA function in [`web/api/`](web/api/) (keeping `GRIDCAST_API_KEY` server-side). When the AKS cluster is offline, the frontend automatically falls back to `/data/index.json` generated daily by `gridcast site-export --out web/public/data` and flags snapshots older than **30 hours** as stale.
- **Schema-locked frontend:** [`web.yml`](.github/workflows/web.yml) regenerates `web/openapi.json` and `web/src/lib/api.d.ts` via `openapi-typescript` and fails CI on any API/UI type drift.

---

## Quick Start

Requires **Python 3.12** and [`uv`](https://docs.astral.sh/uv/) (plus Node.js 22 for `web/` and Docker for container builds).

### 1. Install, Test & Probe Live Sources

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov                        # set GRIDCAST_TEST_DATABASE_URL to include PostgreSQL tests
uv run gridcast probe                      # live connectivity & freshness check for Elia and Open-Meteo
```

### 2. Backtest, Gate & Train Locally

```bash
mkdir -p data
curl -fsSL -o data/ods001.parquet \
  https://opendata.elia.be/api/explore/v2.1/catalog/datasets/ods001/exports/parquet

uv run gridcast weather-history --out data/weather.parquet
uv run gridcast backtest --history data/ods001.parquet --features v1.1 --workers 4 --out models/backtest/v1.1
uv run gridcast backtest --history data/ods001.parquet --weather data/weather.parquet --features v2 --workers 4 --out models/backtest/v2
uv run gridcast gate --candidate models/backtest/v2 --champion models/backtest/v1.1
uv run gridcast train --history data/ods001.parquet --weather data/weather.parquet --features v2 --out models/serving
```

### 3. Build & Run the Single Container Image

```bash
docker build --build-arg MODEL_VERSION=v2 -t gridcast .
docker run --rm -p 8000:8000 -e GRIDCAST_DATABASE_URL=postgresql+psycopg://... gridcast serve
# Or run any pipeline command with the same image:
docker run --rm gridcast probe
```

### 4. Preview the Public Site Locally (No Database Needed)

```bash
cd web
npm ci
uv run python scripts/sample_snapshot.py --out public/data
npm run dev
```

<details>
<summary>Complete CLI reference (<code>gridcast &lt;command&gt;</code>)</summary>

| Area | Command | Description |
| --- | --- | --- |
| **Diagnostics** | `gridcast probe` | Check reachability and freshness of Elia (`ods001`/`ods002`) and Open-Meteo |
| **Database & Daily** | `gridcast db upgrade` / `downgrade` | Run Alembic PostgreSQL schema migrations |
| | `gridcast ingest` | Load Elia history (`ods001`) + operational window (`ods002`) into raw store & PostgreSQL |
| | `gridcast weather` | Archive today's Open-Meteo forecast and national day-ahead weather |
| | `gridcast naive` | Issue the week-ago naive baseline forecast (`P10/P50/P90`) |
| | `gridcast evaluate` | Score past forecasts against measured load (MAE, RMSE, pinball, coverage) |
| | `gridcast report` | Print daily cycle summary as Markdown |
| | `gridcast watchdog` | Exit non-zero if tomorrow's forecast, weather, or today's steps are missing |
| **Modeling** | `gridcast weather-history` | Download Open-Meteo `previous_day2` & ERA5 archive weather for `v2` |
| | `gridcast backtest` | Run rolling-origin backtest across 52 weeks (`--workers N`) |
| | `gridcast gate` | Validate a candidate backtest against promotion gate rules |
| | `gridcast train` | Train final `P10/P50/P90` LightGBM models + conformal calibrator |
| | `gridcast backtest-import` | Store backtest series in PostgreSQL as `source=backtest` for site comparison |
| **Azure ML & Journal** | `gridcast snapshot` | Export history + optional weather Parquet snapshot for Azure ML |
| | `gridcast pipeline <subcommand>` | Run `backtest`, `gate`, `train`, or generate `spec`, `reference`, `tags`, `summary` |
| | `gridcast journal <subcommand>` | Record `gate` verdicts, `decision` (promote/rollback), and workflow `run` outcomes |
| **Serving & Site** | `gridcast serve` | Launch the FastAPI HTTP server (`uvicorn`) |
| | `gridcast site-export` | Export static JSON snapshot + `index.json` for `web/` |
| | `gridcast openapi` | Print OpenAPI JSON schema without requiring a database |

</details>

---

## Repository Layout & Documentation

```text
.
├── src/gridcast/
│   ├── domain/       # Pure contract, Belgian calendar, leak-free features, weather & metrics (no I/O)
│   ├── sources/      # Resilient HTTP clients for Elia Open Data and Open-Meteo
│   ├── data/         # Ingestion, Pandera validation, naive baseline, evaluation & watchdog
│   ├── storage/      # SQLAlchemy models, PostgreSQL repositories & Alembic migrations
│   ├── modeling/     # LightGBM quantile training, split-conformal calibration, backtest & gate
│   ├── pipeline/     # Azure ML job specs, history snapshots, registry helpers & decision journal
│   ├── api/          # FastAPI routes, 7-step fallback chain, EV charging windows & snapshot export
│   ├── cli.py        # Unified `gridcast <command>` entry point
│   └── settings.py   # `GRIDCAST_*` environment settings (Pydantic)
├── azureml/          # Azure ML pipeline YAML, components, training Dockerfile & environment
├── infra/            # Modular Bicep IaC for Switzerland North & Static Web Apps
├── k8s/              # Kustomize manifests: Argo Rollouts canary, smoke analysis, kind end-to-end test
├── web/              # Public Astro + React + ECharts dashboard & SWA Python proxy
├── notebooks/        # Executed modeling walkthrough notebooks (v1 and v2)
├── docs/             # Modeling deep dives & data-source findings
└── tests/            # Offline pytest suite (mocked HTTP fixtures + optional PostgreSQL integration)
```

| Document / Notebook | What it covers |
| --- | --- |
| [`docs/model-v1.md`](docs/model-v1.md) & [`notebooks/model_v1.ipynb`](notebooks/model_v1.ipynb) | Features `v1`/`v1.1`, split-conformal calibration, 52-week backtests, improvement ablation table & negative control |
| [`docs/model-v2.md`](docs/model-v2.md) & [`notebooks/model_v2.ipynb`](notebooks/model_v2.ipynb) | Honest 09:00 `previous_day2` weather vs. ERA5 reanalysis, feature selection & winter/Christmas breakthroughs |
| [`docs/data-sources.md`](docs/data-sources.md) | Empirical probe findings on Elia `ods001`/`ods002` publication lags, missing intervals & Open-Meteo archives |
| [`azureml/README.md`](azureml/README.md) | Azure ML pipeline steps, `gridcast-history` data assets, tag schema & comparison modes |
| [`infra/README.md`](infra/README.md) | Bicep modules, Azure for Students cost breakdown, OIDC setup & deploy/teardown guide |
| [`k8s/README.md`](k8s/README.md) | Canary steps and checks, measured requests/limits, security & plain-HTTP simplification, `deploy` workflow and its Azure ML fallback |
| [`web/README.md`](web/README.md) | Astro dashboard live/snapshot architecture, OpenAPI type generation & Playwright testing |

---

## Infrastructure & Data Attribution

All Azure infrastructure is defined in Bicep under [`infra/main.bicep`](infra/main.bicep) and sized for **Azure for Students** in `switzerlandnorth` (plus a Free **Static Web App** in `westeurope`):

- **Storage Account (`raw`) & Azure ML (`mlw-gridcast`)** with scale-to-zero `cpu-cluster` (`0..1` nodes, billed only while jobs execute).
- **Azure Database for PostgreSQL Flexible Server (`B1ms`, 32 GB)** keeping forecasts, scores, and decisions accessible even when AKS is stopped.
- **Azure Container Registry & Key Vault** + passwordless **User-Assigned Managed Identity** (`github-identity.bicep`) via GitHub OIDC.
- **Optional AKS cluster (`2 x B2s`)** enabled with `GRIDCAST_DEPLOY_AKS=true` — easily stopped (`az aks stop`) between demos without losing history; the API is a LoadBalancer Service over plain HTTP, a documented simplification.

**Data Sources:** Historical and operational Belgian grid load and benchmark forecasts come from **Elia Open Data** ([`ods001`](https://opendata.elia.be/explore/dataset/ods001/) and [`ods002`](https://opendata.elia.be/explore/dataset/ods002/)) under the *Elia Open Data Licence*. Day-ahead weather forecasts and historical ERA5 reanalysis are sourced from **Open-Meteo** ([Forecast](https://open-meteo.com/), Previous Runs, and Historical Weather APIs).
