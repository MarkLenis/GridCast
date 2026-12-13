# GridCast site

Astro (static) with React islands and ECharts, from the Claude Design project "GridCast Site".
Pages:

- **Tomorrow:** signal (green, amber or red per hour), solar by province, day-ahead prices, charging
- **Now:** generation mix, cross-border flows
- **Forecast:** load forecast, quality (load, wind, solar), model
- **Data:** every series as JSON or CSV, how to cite
- **System:** how it runs, architecture, API, about

`/charging`, `/quality` and `/model` redirect to their new addresses.

## Data

Every island asks for an API path such as `/v1/history?days=7&resolution=15min`
(`src/lib/data.ts`):

- **Live:** `/api/healthz` answers within 2 s, so requests go to `/api/...`. The SWA function in
  `api/` forwards GETs to `GRIDCAST_API_URL` with `GRIDCAST_API_KEY` and answers 503 while the
  cluster is off.
- **Snapshot:** otherwise `/data/index.json` maps each path to a file that
  `gridcast site-export --out web/public/data` wrote. The daily run exports it; a snapshot older
  than 30 h is shown as stale.

**Elia in the browser:** wind, solar, measured load, generation, flows and CO2 intensity come
straight from Elia Open Data's Explore API, which allows any origin (`src/lib/elia.ts`). The
tomorrow signal is load forecast minus Elia's wind and solar forecasts, rated against thirds of
the measured residual over the last 28 days (`src/lib/signal.ts`). Without Elia the home page
falls back to the charging window.

Day-ahead prices (`/v1/prices/today`, `/v1/prices/tomorrow`, Energy-Charts, CC BY 4.0) exist only
in the snapshot, since Energy-Charts does not allow browsers: the live API answers them with 404
and the page reads the snapshot file. Their type is `PricesOut` in `src/gridcast/api/schemas.py`;
tomorrow is under `missing` until it is published, early afternoon Brussels time.

Types come from the API: `uv run gridcast openapi --out web/openapi.json && npm run types`.
CI fails when they drift.

## Develop

```
npm ci
uv run python scripts/sample_snapshot.py --out public/data   # synthetic data, no database
npm run dev
```

`--degraded` leaves out tomorrow's model forecast and prices to show the Elia fallback.

## Test

```
npm test                  # unit tests (vitest)
npm run build
npx playwright test       # the built site without an API, desktop and 375 px
```

The browser tests expect the sample exported with `--now 2026-12-08T07:30:00+00:00`, and answer
Elia's requests with synthetic data (`e2e/elia-mock.ts`). Locally,
point them at the preinstalled Chromium with `PW_CHROMIUM=/path/to/chromium`.

## Deploy

The `site` workflow uploads `dist/` to the storage account's static website, with an
extension-less copy of each page so `/forecast` resolves. Static Web Apps is not offered in
this subscription's regions, so `api/` and `public/staticwebapp.config.json` are not deployed
and the site runs in snapshot mode.
