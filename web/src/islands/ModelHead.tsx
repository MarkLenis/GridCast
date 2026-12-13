import { Blueprint, Empty } from "../components/ui";
import { type DailyMetrics, type Decisions, type Model, type Status, paths } from "../lib/data";
import { lifecycleMarks } from "../lib/marks";
import { ready, useCompact, useData, useSite } from "../lib/site";
import { dayDate, shortDate, versionLabel } from "../lib/time";

/** Backtest evidence per model family: docs/model-v1.md and docs/model-v2.md, 52 weeks to 6 Dec 2026. */
export const VERSIONS = [
  { version: "v1", mae: 297, text: "Calendar and load lags.", color: "var(--color-accent-300)" },
  { version: "v1.1", mae: 294, text: "Adds calendar-aware reference days and the last whole day.", color: "var(--color-accent-500)" },
  { version: "v2", mae: 245, text: "Adds the day-ahead temperature forecast. 16.5% below v1.1.", color: "var(--color-accent-800)" },
] as const;
const WORST = Math.max(...VERSIONS.map((v) => v.mae));
const colorOf = (version: string) => VERSIONS.find((v) => v.version === versionLabel(version))?.color ?? "var(--color-accent-700)";
const darkText = (version: string) => versionLabel(version) !== "v1";

export interface Segment {
  version: string;
  first: string;
  last: string;
  days: number;
}

/** Consecutive live days served by the same model version. */
export function servedSegments(daily: DailyMetrics): Segment[] {
  const out: Segment[] = [];
  for (const d of daily.days) {
    const ref = d.gridcast;
    if (!ref || ref.backtest) continue;
    const seg = out[out.length - 1];
    if (seg && seg.version === ref.model_version) {
      seg.last = d.day;
      seg.days++;
    } else out.push({ version: ref.model_version, first: d.day, last: d.day, days: 1 });
  }
  return out;
}

function Timeline({ daily, decisions }: { daily: DailyMetrics; decisions: Decisions | null }) {
  const segments = servedSegments(daily);
  if (!segments.length)
    return <Empty>No live day has been scored yet. Until then the year-long backtest below is the evidence for the model.</Empty>;
  const first = dayDate(segments[0].first).getTime();
  const last = dayDate(segments[segments.length - 1].last).getTime() + 86_400_000;
  const at = (iso: string) => `${(((new Date(iso).getTime() - first) / (last - first)) * 100).toFixed(2)}%`;
  const total = segments.reduce((a, s) => a + s.days, 0);
  const rejected = (decisions?.decisions ?? []).filter((d) => d.kind === "gate_rejected" && new Date(d.decided_at).getTime() >= first);
  const marks = lifecycleMarks(daily.live_since, decisions?.decisions ?? []);
  const label = (s: Segment) => {
    const rolled = marks.some((m) => m.day === s.first && m.label.startsWith("rolled back"));
    return `${shortDate(dayDate(s.first))}${rolled ? ", rolled back" : ""}`;
  };
  return (
    <div>
      <div className="served">
        {segments.map((s) => (
          <span
            key={s.first}
            style={{ flex: s.days, background: colorOf(s.version), color: darkText(s.version) ? "var(--color-bg)" : "var(--color-accent-900)" }}
            title={`${versionLabel(s.version)}: ${shortDate(dayDate(s.first))} to ${shortDate(dayDate(s.last))}`}
          >
            {s.days / total > 0.06 ? versionLabel(s.version) : ""}
          </span>
        ))}
      </div>
      <div className="served-marks">
        {rejected.map((d) => (
          <span key={d.decided_at} style={{ left: at(d.decided_at) }} title={`${shortDate(d.decided_at)}: rejected at the gate`}>
            <i />
            <b className="hide-mobile">{shortDate(d.decided_at)}</b>
          </span>
        ))}
      </div>
      <div className="served-labels">
        <span style={{ left: 0 }}>{shortDate(dayDate(segments[0].first))}, daily started</span>
        {segments.slice(1).map((s) => (
          <span key={s.first} style={{ left: at(`${s.first}T00:00:00Z`) }} className="hide-mobile">
            {label(s)}
          </span>
        ))}
      </div>
      {rejected.length > 0 && (
        <div className="legend" style={{ marginTop: 10 }}>
          <span>
            <i style={{ width: 9, height: 9, border: "1.5px solid var(--color-text)" }} />
            Candidate rejected at the gate
          </span>
        </div>
      )}
    </div>
  );
}

/** The feature sets and their backtest error; `serving` is the feature set of the model that serves. */
function VersionCards({ serving, compact }: { serving: string | null; compact: boolean }) {
  const stage = (v: string) => (serving === v ? "serving" : "passed the gate");
  const meter = (v: (typeof VERSIONS)[number]) => (
    <div className="meter">
      <i style={{ width: `${((v.mae / WORST) * 100).toFixed(1)}%`, background: v.color }} />
    </div>
  );
  return (
    <div>
      <h3 style={{ margin: "0 0 12px" }}>Feature sets</h3>
      {compact ? (
        <div data-testid="versions">
          {VERSIONS.map((v) => (
            <div key={v.version} className="list-item" style={{ display: "block" }}>
              <div className="row between baseline">
                <span style={{ fontSize: 16 }}>
                  {v.version} · {stage(v.version)}
                </span>
                <span className="list-num">{v.mae} MW</span>
              </div>
              {meter(v)}
              <div className="sm muted">{v.text}</div>
            </div>
          ))}
        </div>
      ) : (
        <div className="grid-3" data-testid="versions">
          {VERSIONS.map((v) => (
            <Blueprint key={v.version} className="kpi">
              <h6>
                {v.version} · {stage(v.version)}
              </h6>
              <div className="big-num">{v.mae} MW</div>
              {meter(v)}
              <div className="sm muted">{v.text}</div>
            </Blueprint>
          ))}
        </div>
      )}
      <p className="sm muted" style={{ margin: "14px 0 0" }}>
        MAE on the year-long backtest below.
      </p>
    </div>
  );
}

/** What is serving now: header, the versions with their backtest error and the history of served versions. */
export default function ModelHead() {
  const compact = useCompact();
  const site = useSite();
  const status = useData<Status>(paths.status);
  const model = useData<Model>(paths.model);
  const daily = useData<DailyMetrics>(paths.daily);
  const decisions = useData<Decisions>(paths.decisions);
  const served = ready(status) ? status.serving_model : null;
  const version = site?.version ?? served;
  const config = ready(model) ? (model.metadata.config as { feature_set?: string; num_boost_round?: number } | undefined) : undefined;
  const lastGate = ready(decisions) ? decisions.decisions.find((d) => d.kind === "gate_passed" || d.kind === "promoted") : undefined;
  const features = config?.feature_set ?? lastGate?.features ?? null;
  const degraded = !!site?.degraded;
  const rounds = config?.num_boost_round ?? 400;
  const stage = !version ? "none registered yet" : degraded ? "champion, not serving" : "champion";

  let head = "Loading…";
  if (site) {
    if (!version) head = "No model is serving yet. Elia's day-ahead forecast is served instead.";
    else if (degraded) head = `${versionLabel(version)} is unavailable. Elia's day-ahead forecast is served instead.`;
    else head = `${versionLabel(version)} is serving${features ? `, on feature set ${features}` : ""}.`;
  }
  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" data-testid="headline">
          {head}
        </h1>
        <p className="lead" style={{ maxWidth: 760 }} data-testid="model-lead">
          LightGBM with one booster per quantile, {rounds} rounds each, trained on the last 10 years of target days
          {compact ? "" : ". P10 and P90 are moved out on the last 28 training days until the interval covers 80% of them"}. {versionLabel(version)} is the version in the Azure ML registry; the feature set says which inputs it uses. Stage:{" "}
          {stage}.
        </p>
      </div>
      <VersionCards serving={degraded || !version ? null : features} compact={compact} />
      <div>
        <h3 style={{ margin: "0 0 12px" }}>Which registry version served, and when</h3>
        {ready(daily) ? <Timeline daily={daily} decisions={ready(decisions) ? decisions : null} /> : <Empty>{daily instanceof Error ? "Not available right now." : "Loading…"}</Empty>}
      </div>
    </>
  );
}
