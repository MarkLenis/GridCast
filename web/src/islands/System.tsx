import { useMemo, useState } from "react";
import { Blueprint, Empty } from "../components/ui";
import { type Decisions, type Forecast, type Runs, type Status, type WorkflowRun, paths } from "../lib/data";
import { type Cell, duration, runGrid, runNote } from "../lib/runs";
import { ready, useCompact, useData, useSite } from "../lib/site";
import { decisionRow } from "../lib/text";
import { shortDate, versionLabel } from "../lib/time";

const FLOW = [
  ["Ingest", "Elia load, Open-Meteo weather"],
  ["Forecast", "P10, P50, P90 for tomorrow"],
  ["Evaluate", "Against Elia and a naive baseline"],
  ["Retrain", "Azure ML pipeline"],
  ["Gate", "Candidate must beat the champion"],
  ["Canary", "A share of live traffic"],
  ["Promote or roll back", "Logged as a decision"],
];

const utcClock = (iso: string) => new Date(iso).toISOString().slice(11, 16);
const when = (r: WorkflowRun) => `${shortDate(r.started_at)}, ${utcClock(r.started_at)} UTC`;

function Detail({ run }: { run: WorkflowRun | null }) {
  if (!run) return <Blueprint className="run-detail"><div className="sm muted">No run selected.</div></Blueprint>;
  return (
    <Blueprint className="run-detail">
      <div className="card-title" data-testid="run-title">
        {run.workflow} · {run.status === "ok" ? "succeeded" : "failed"}
      </div>
      <div className="sm muted">
        {when(run)} · {run.trigger} · {duration(run)}
      </div>
      <div className="sm" style={{ flex: 1 }}>
        {runNote(run)}
      </div>
      {run.run_url && (
        <a href={run.run_url} target="_blank" rel="noreferrer" className="sm" style={{ color: "var(--color-accent-700)" }}>
          Open in GitHub Actions
        </a>
      )}
    </Blueprint>
  );
}

function Canary({ live, decisions }: { live: boolean; decisions: Decisions | null }) {
  const [counts, setCounts] = useState<Record<string, number> | null>(null);
  const [busy, setBusy] = useState(false);
  const promoted = decisions?.decisions.find((d) => d.kind === "promoted");
  async function run() {
    setBusy(true);
    const seen: Record<string, number> = {};
    for (let batch = 0; batch < 40; batch++) {
      const answers = await Promise.all(
        Array.from({ length: 5 }, () =>
          fetch("/api/v1/forecasts/tomorrow", { cache: "no-store" })
            .then((r) => (r.ok ? (r.json() as Promise<Forecast>) : null))
            .catch(() => null),
        ),
      );
      for (const f of answers) {
        const key = f ? (f.degraded ? `${f.source} (degraded)` : versionLabel(f.model_version)) : "error";
        seen[key] = (seen[key] ?? 0) + 1;
      }
      setCounts({ ...seen });
    }
    setBusy(false);
  }
  const shades = ["var(--color-accent-700)", "var(--color-accent-400)", "var(--color-neutral-400)", "var(--color-neutral-700)"];
  if (!live) {
    return (
      <div className="stack gap-12">
        <div style={{ fontSize: 16 }}>
          {promoted ? `Last promotion · ${shortDate(promoted.decided_at)}: ${promoted.summary}` : "No candidate has gone through a canary yet."}
        </div>
        <div className="sm muted">The live split appears here when the API is on.</div>
      </div>
    );
  }
  const entries = Object.entries(counts ?? {});
  return (
    <div className="stack gap-12">
      <div className="canary">
        {entries.length ? entries.map(([k, n], i) => <i key={k} style={{ flex: n, background: shades[i % shades.length] }} />) : <i style={{ flex: 1, background: "var(--color-neutral-200)" }} />}
      </div>
      <div className="row wrap gap-20" style={{ fontSize: 16 }}>
        {entries.map(([k, n], i) => (
          <span key={k} className="row gap-8">
            <i className="sw-sq" style={{ background: shades[i % shades.length] }} />
            {k} · {n} responses
          </span>
        ))}
        <button type="button" className="btn btn-secondary" style={{ marginLeft: "auto", minHeight: 44 }} disabled={busy} onClick={run}>
          {busy ? "Sending…" : "Send 200 requests to /v1/forecasts/tomorrow"}
        </button>
      </div>
    </div>
  );
}

export default function System() {
  const site = useSite();
  const compact = useCompact();
  const status = useData<Status>(paths.status);
  const runs = useData<Runs>(paths.runs);
  const decisions = useData<Decisions>(paths.decisions);
  const [picked, setPicked] = useState<Cell | null>(null);
  const days = compact ? 14 : 30;
  const grid = useMemo(() => (ready(runs) ? runGrid(runs.runs, runs.end, days) : []), [runs, days]);
  const latest = ready(runs) ? [...runs.runs].sort((a, b) => b.started_at.localeCompare(a.started_at)) : [];
  const selected = picked?.run ?? latest.find((r) => r.workflow === "daily") ?? latest[0] ?? null;

  let head = "Loading…";
  if (ready(status)) {
    const n = status.days_unattended;
    head = status.unattended_since ? `${n} ${n === 1 ? "day" : "days"} without manual intervention.` : "No scheduled run has completed yet.";
  } else if (status instanceof Error) head = "Runs start on a schedule.";
  // Every seventh day counted back from the last, so the newest day is always labelled.
  const dayLabels = grid[0]?.cells.map((c, i) => ((days - 1 - i) % 7 === 0 ? shortDate(`${c.day}T12:00:00Z`) : "")) ?? [];

  return (
    <>
      <div className="stack gap-16">
        <h1 className="display" data-testid="headline">
          {head}
        </h1>
        <p className="lead" style={{ maxWidth: 760 }}>
          Runs start on a schedule. Models are admitted, promoted and rolled back by rules, and every decision is logged.
        </p>
      </div>

      {compact ? (
        <div className={`flow-v${site?.mode === "live" ? " live" : ""}`}>
          <i className="rail" />
          <i className="dot" />
          {FLOW.map(([t, s]) => (
            <div key={t}>
              <b>{t}</b>
              <span>{s}</span>
            </div>
          ))}
        </div>
      ) : (
      <div>
        <div className="flow">
          {FLOW.map(([t, s], i) => (
            <div key={t} className="flow-item">
              {i > 0 && (
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--color-neutral-600)" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M5 12h14" />
                  <path d="m12 5 7 7-7 7" />
                </svg>
              )}
              <Blueprint className="step">
                <b>{t}</b>
                <span>{s}</span>
              </Blueprint>
            </div>
          ))}
        </div>
        <div className={`travel${site?.mode === "live" ? " live" : ""}`}>
          <i />
        </div>
      </div>
      )}

      <div className="runs-layout">
        <div className="runs-grid">
          <h3 style={{ margin: "0 0 6px" }}>Runs, last {days} days</h3>
          {runs instanceof Error && <Empty>The run journal is not available right now.</Empty>}
          {grid.map((row) => (
            <div key={row.workflow} className="runs-row">
              <span>{row.workflow}</span>
              <div className="cells">
                {row.cells.map((c) => (
                  <button
                    key={c.day}
                    type="button"
                    className={`cell ${c.status ?? ""}`}
                    aria-label={`${row.workflow} ${c.day}: ${c.status === "ok" ? "succeeded" : c.status === "fail" ? "failed" : "no run"}`}
                    aria-pressed={!!c.run && c.run === selected}
                    disabled={!c.run}
                    onMouseEnter={() => c.run && !compact && setPicked(c)}
                    onClick={() => c.run && setPicked(c)}
                  />
                ))}
              </div>
            </div>
          ))}
          {grid.length > 0 && (
            <div className="runs-row">
              <span />
              <div className="cells xs muted">
                {dayLabels.map((l, i) => (
                  <span key={i} className="cell-label">
                    {l}
                  </span>
                ))}
              </div>
            </div>
          )}
          <div className="legend">
            <span>
              <i className="cell ok" style={{ width: 10, height: 10 }} />
              Succeeded
            </span>
            <span>
              <i className="cell fail" style={{ width: 10, height: 10 }} />
              Failed
            </span>
          </div>
        </div>
        <Detail run={selected} />
      </div>

      <div>
        <h3 style={{ margin: "0 0 10px" }}>Decisions</h3>
        {ready(decisions) && decisions.decisions.length === 0 && <Empty>No model decision has been logged yet.</Empty>}
        {ready(decisions) && decisions.decisions.length > 0 && compact && (
          <div data-testid="decisions">
            {decisions.decisions.map((d) => {
              const r = decisionRow(d);
              return (
                <div key={d.decided_at + d.kind} className="decision-item">
                  <div className="row between baseline">
                    <span className="decision-kind">{r.decision}</span>
                    <span className="small muted">{r.url ? <a href={r.url}>{r.date}</a> : r.date}</span>
                  </div>
                  <div className="sm">{r.model}</div>
                  <div className="small muted">{[r.numbers, r.reason].filter(Boolean).join(". ")}</div>
                </div>
              );
            })}
          </div>
        )}
        {ready(decisions) && decisions.decisions.length > 0 && !compact && (
          <div className="scroll-x">
            <table className="table decisions" data-testid="decisions">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Decision</th>
                  <th>Model</th>
                  <th>Numbers</th>
                  <th>Reason</th>
                </tr>
              </thead>
              <tbody>
                {decisions.decisions.map((d) => {
                  const r = decisionRow(d);
                  return (
                    <tr key={d.decided_at + d.kind}>
                      <td className="nowrap">{r.url ? <a href={r.url}>{r.date}</a> : r.date}</td>
                      <td className="nowrap">{r.decision}</td>
                      <td>{r.model}</td>
                      <td>{r.numbers}</td>
                      <td>{r.reason}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div>
        <h3 style={{ margin: "0 0 10px" }}>Canary split</h3>
        <Canary live={site?.mode === "live"} decisions={ready(decisions) ? decisions : null} />
      </div>
    </>
  );
}
