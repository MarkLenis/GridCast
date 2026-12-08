import { useState } from "react";
import { Blueprint } from "../components/ui";
import { ready, useCompact, useData, useSite } from "../lib/site";
import { sampleJson } from "../lib/text";

/** Every read-only route, the request the sample shows, and the snapshot file that holds it. */
export const ENDPOINTS = [
  { path: "/v1/forecasts/{day}", request: "/v1/forecasts/tomorrow", file: "forecasts/tomorrow.json", text: "P10, P50 and P90 for every interval of a local day, with source, model version, method, issue time and the degraded flag." },
  { path: "/v1/forecasts/{day}/elia", request: "/v1/forecasts/tomorrow/elia", file: "forecasts/tomorrow-elia.json", text: "Elia's own forecast for the day, to compare with ours. 404 before Elia publishes it." },
  { path: "/v1/charging-windows/{day}", request: "/v1/charging-windows/tomorrow?hours=3&count=3", file: "charging-windows/tomorrow-3h.json", text: "Non-overlapping windows with the lowest and the highest expected load. Query: hours, count." },
  { path: "/v1/metrics/charging-windows", request: "/v1/metrics/charging-windows?days=14&hours=3", file: "metrics/charging-windows-3h.json", text: "Per day: measured load in the recommended window minus the best window, and the hit rate." },
  { path: "/v1/metrics/summary", request: "/v1/metrics/summary", file: null, text: "MAE, RMSE, coverage, pinball, skill against naive and MAE by day type, per series." },
  { path: "/v1/metrics/daily", request: "/v1/metrics/daily", file: "metrics/daily.json", text: "Scores of every series for each measured day, and which forecast was ours." },
  { path: "/v1/history", request: "/v1/history?days=7&resolution=15min", file: "history/7d.json", text: "Measured load and every forecast series per step, and which of our forecasts is shown for each day: live or backtest. Query: days, resolution." },
  { path: "/v1/model", request: "/v1/model", file: "model.json", text: "Served model version and training metadata." },
  { path: "/v1/runs", request: "/v1/runs?days=30", file: "runs.json", text: "Workflow runs (daily, train, watchdog) with their steps." },
  { path: "/v1/status", request: "/v1/status", file: "status.json", text: "Load freshness, tomorrow's stored forecast, latest run per workflow, days without manual runs." },
  { path: "/v1/decisions", request: "/v1/decisions", file: "decisions.json", text: "Gate verdicts, promotions and rollbacks, latest first." },
] as const;

export default function ApiExplorer() {
  const site = useSite();
  const compact = useCompact();
  const [picked, setPicked] = useState(0);
  const ep = ENDPOINTS[picked];
  const live = site?.mode === "live";
  const answer = useData<unknown>(ep.file || live ? ep.request : null);
  let sample = "Loading…";
  if (!ep.file && !live) sample = "No sample here: the snapshot does not hold this route. The response schema is in openapi.json.";
  else if (answer instanceof Error) sample = "Not available right now.";
  else if (ready(answer)) sample = sampleJson(answer);

  return (
    <div className="api-layout">
      <div className={compact ? "scroll-x" : undefined}>
        <div className="api-list" role="tablist" aria-label="Endpoints">
          {ENDPOINTS.map((e, i) => (
            <button key={e.path} type="button" role="tab" aria-selected={i === picked} onClick={() => setPicked(i)}>
              {e.path}
            </button>
          ))}
        </div>
      </div>
      <Blueprint className="api-detail">
        <h4 className="chart-title" data-testid="api-path">
          GET {ep.path}
        </h4>
        <p style={{ fontSize: 16, margin: "8px 0 14px", maxWidth: 560 }}>{ep.text}</p>
        <dl className="api-facts">
          <dt>Snapshot file</dt>
          <dd>{ep.file ? <a href={`/data/${ep.file}`}>/data/{ep.file}</a> : "Not in the snapshot: the site computes this view from metrics/daily.json."}</dd>
          <dt>Right now</dt>
          <dd>{!site ? "Checking…" : live ? "200 from the live API." : "503 from the proxy. The site reads the snapshot instead."}</dd>
        </dl>
        <pre className="code api-sample" data-testid="api-sample">
          {sample}
        </pre>
      </Blueprint>
    </div>
  );
}
