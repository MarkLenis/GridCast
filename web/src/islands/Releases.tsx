import { Fragment, useState } from "react";
import { Blueprint, Empty } from "../components/ui";
import { type Decision, type Decisions, type Forecast, type Model, paths } from "../lib/data";
import { ready, useData, useSite } from "../lib/site";
import { decisionRow } from "../lib/text";
import { dayDate, longDate, shortDate, versionLabel } from "../lib/time";

// From a passed gate to traffic: what each step checks (train.yml, deploy.yml, k8s/).
const PATH = [
  ["Azure ML pipeline", "Backtest, gate and final fit on cpu-cluster"],
  ["Model registry", "Registered as challenger, tagged with data asset, commit and job"],
  ["Container image", "Model baked in; tag <api>-<commit>-m<model> in ACR"],
  ["Canary on AKS", "Argo Rollouts sends half the traffic to one new pod"],
  ["Analysis", "Smoke test 3 times, 20 s apart, against the stable pods"],
  ["Promote or abort", "Argo marks the image stable, or rolls back on its own"],
];

const EVERY = [
  "Sane output: every day complete, P10 ≤ P50 ≤ P90, values 3,000–20,000 MW.",
  "Beats the naive baseline (the same slot a week earlier): skill above zero.",
  "Calibrated interval: P10–P90 covers 70–90% of readings.",
];
const CHAMPION = [
  ["Retrain, same features", "MAE at most 5% above the champion's on at least 28 common days. Rolled out right after training."],
  ["New feature set", "MAE at most 1% above, on at least 28 common days, then a shadow period before it may serve."],
];

const CHECK_NAME: Record<string, string> = {
  sane_output: "Sane output",
  beats_naive: "Beats naive",
  calibrated_interval: "Calibrated interval",
  not_worse_than_champion: "Not worse than champion",
};

type Check = { name: string; ok: boolean; detail: string };
const checksOf = (d: Decision) => ((d.detail as { checks?: Check[] }).checks ?? []).filter((c) => c && typeof c.name === "string");

function Arrow() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--color-neutral-600)" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M5 12h14" />
      <path d="m12 5 7 7-7 7" />
    </svg>
  );
}

function DecisionList({ decisions }: { decisions: Decision[] }) {
  return (
    <div data-testid="decisions">
      {decisions.map((d) => {
        const r = decisionRow(d);
        const checks = checksOf(d);
        return (
          <details key={d.decided_at + d.kind} className="decision">
            <summary>
              <span className="nowrap small muted">{r.date}</span>
              <span className="decision-kind nowrap">{r.decision}</span>
              <span>{r.model}</span>
              <span className="sm muted grow">{[r.numbers, r.reason].filter(Boolean).join(". ")}</span>
            </summary>
            <div className="decision-body">
              {checks.length > 0 ? (
                <ul className="checks">
                  {checks.map((c) => (
                    <li key={c.name} className={c.ok ? "ok" : "fail"}>
                      <b>{c.ok ? "✓" : "✗"}</b> {CHECK_NAME[c.name] ?? c.name}: <span className="muted">{c.detail.replace(/P10-P90/g, "P10–P90").replace(/(\d)\.\.(\d)/g, "$1–$2")}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="sm muted">{d.summary}</div>
              )}
              {d.run_url && (
                <a href={d.run_url} className="sm" target="_blank" rel="noreferrer">
                  Open the run in GitHub Actions
                </a>
              )}
            </div>
          </details>
        );
      })}
    </div>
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


type Meta = {
  rows?: number;
  trained_from?: string;
  trained_through?: string;
  margin?: number;
  gridcast_version?: string;
  config?: { feature_set?: string; num_boost_round?: number; learning_rate?: number; num_leaves?: number; min_data_in_leaf?: number; feature_fraction?: number; calibration_days?: number; seed?: number };
};

export default function Releases() {
  const site = useSite();
  const model = useData<Model>(paths.model);
  const decisions = useData<Decisions>(paths.decisions);
  const meta = ready(model) ? (model.metadata as Meta) : null;
  const c = meta?.config ?? {};

  let head = "Loading…";
  if (ready(model)) head = `${versionLabel(model.version)} is serving${c.feature_set ? `, on feature set ${c.feature_set}` : ""}.`;
  else if (model instanceof Error) head = "How a model reaches the API.";

  const facts: [string, string][] = meta
    ? [
        ["Registry version", ready(model) ? versionLabel(model.version) : "–"],
        ["API", ready(model) ? model.api_version : "–"],
        ["Feature set", c.feature_set ?? "–"],
        ["Trained on", meta.trained_from && meta.trained_through ? `${shortDate(dayDate(meta.trained_from))} ${meta.trained_from.slice(0, 4)} to ${longDate(dayDate(meta.trained_through))}` : "–"],
        ["Boosting", `${c.num_boost_round ?? "–"} rounds, learning rate ${c.learning_rate ?? "–"}, ${c.num_leaves ?? "–"} leaves, at least ${c.min_data_in_leaf ?? "–"} rows a leaf`],
        ["Interval", `P10–P90 widened by ${meta.margin != null ? Math.round(meta.margin) : "–"} MW on the last ${c.calibration_days ?? 28} training days`],
      ]
    : [];

  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" data-testid="headline">
          {head}
        </h1>
        <p className="lead" style={{ maxWidth: 760 }}>
          A model reaches the API only through the gate and a canary. Each model and API pair ships as one image, so a release is tested and rolled back as a whole.
        </p>
      </div>

      <section className="stack gap-12">
        <h3 style={{ margin: 0 }}>Serving now</h3>
        {meta ? (
          <dl className="facts" data-testid="serving" style={{ marginTop: 0 }}>
            {facts.map(([k, v]) => (
              <Fragment key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </Fragment>
            ))}
          </dl>
        ) : (
          <Empty>{model instanceof Error ? "The serving model is not available right now." : "Loading…"}</Empty>
        )}
      </section>

      <section className="stack gap-12">
        <h3 style={{ margin: 0 }}>From training to traffic</h3>
        <div className="arch-steps" data-testid="release-path">
          {PATH.map(([t, s], i) => (
            <Fragment key={t}>
              {i > 0 && <Arrow />}
              <Blueprint className="arch-step">
                <b>{t}</b>
                <span>{s}</span>
              </Blueprint>
            </Fragment>
          ))}
        </div>
        <p className="sm muted" style={{ margin: 0, maxWidth: 820 }}>
          CI tests the failure path too: in a kind cluster it gives a candidate a wrong database password, the analysis catches the broken forecasts and Argo aborts the rollout.
        </p>
      </section>

      <div className="grid-2" style={{ gap: 40 }}>
        <section>
          <h3 style={{ margin: "0 0 10px" }}>Gate: every candidate</h3>
          <ol className="gate">
            {EVERY.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ol>
        </section>
        <section>
          <h3 style={{ margin: "0 0 10px" }}>Gate: against the champion</h3>
          <dl className="facts" style={{ marginTop: 0, fontSize: 16 }}>
            {CHAMPION.map(([k, v]) => (
              <Fragment key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </Fragment>
            ))}
          </dl>
        </section>
      </div>

      <section className="stack gap-12">
        <div className="section-title">
          <h3 style={{ margin: 0 }}>Decisions</h3>
          <span className="sm muted">Open one to see every check</span>
        </div>
        {decisions instanceof Error && <Empty>The decision log is not available right now.</Empty>}
        {ready(decisions) && decisions.decisions.length === 0 && <Empty>No model decision has been logged yet.</Empty>}
        {ready(decisions) && decisions.decisions.length > 0 && <DecisionList decisions={decisions.decisions} />}
      </section>

      <section>
        <h3 style={{ margin: "0 0 10px" }}>Canary split</h3>
        <Canary live={site?.mode === "live"} decisions={ready(decisions) ? decisions : null} />
      </section>
    </>
  );
}
