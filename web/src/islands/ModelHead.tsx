import { Blueprint, Empty } from "../components/ui";
import { type DailyMetrics, type Decisions, type Model, type Status, paths } from "../lib/data";
import { ready, useData, useSite } from "../lib/site";
import { dayDate, shortDate, versionLabel } from "../lib/time";

const FEATURE_TEXT: Record<string, string> = {
  v1: "calendar and load lags",
  "v1.1": "calendar, load lags, reference days",
  v2: "v1.1 and day-ahead temperature",
};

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

function Timeline({ daily, decisions, serving }: { daily: DailyMetrics; decisions: Decisions | null; serving: string | null }) {
  const segments = servedSegments(daily);
  if (!segments.length)
    return <Empty>No live day has been scored yet. Until then the year-long backtest below is the evidence for the model.</Empty>;
  const first = dayDate(segments[0].first).getTime();
  const last = dayDate(segments[segments.length - 1].last).getTime() + 86_400_000;
  const at = (iso: string) => `${(((new Date(iso).getTime() - first) / (last - first)) * 100).toFixed(2)}%`;
  const total = segments.reduce((a, s) => a + s.days, 0);
  const rejected = (decisions?.decisions ?? []).filter((d) => d.kind === "gate_rejected" && new Date(d.decided_at).getTime() >= first);
  return (
    <div>
      <div className="served">
        {segments.map((s) => (
          <span key={s.first} className={s.version === (serving ?? segments[segments.length - 1].version) ? undefined : "alt"} style={{ flex: s.days }} title={`${versionLabel(s.version)}: ${shortDate(dayDate(s.first))} to ${shortDate(dayDate(s.last))}`}>
            {s.days / total > 0.06 ? versionLabel(s.version) : ""}
          </span>
        ))}
      </div>
      <div className="served-marks">
        {rejected.map((d) => (
          <i key={d.decided_at} style={{ left: at(d.decided_at) }} title={`${shortDate(d.decided_at)}: rejected at the gate`} />
        ))}
      </div>
      <div className="served-labels">
        <span style={{ left: 0 }}>{shortDate(dayDate(segments[0].first))}, daily started</span>
        {segments.slice(1).map((s) => (
          <span key={s.first} style={{ left: at(`${s.first}T00:00:00Z`) }} className="hide-mobile">
            {shortDate(dayDate(s.first))}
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

/** What is serving now: header, key figures and the history of served versions. */
export default function ModelHead() {
  const site = useSite();
  const status = useData<Status>(paths.status);
  const model = useData<Model>(paths.model);
  const daily = useData<DailyMetrics>(paths.daily);
  const decisions = useData<Decisions>(paths.decisions);
  const served = ready(status) ? status.serving_model : null;
  const version = site?.version ?? served;
  const config = ready(model) ? (model.metadata.config as { feature_set?: string; num_boost_round?: number } | undefined) : undefined;
  const lastGate = ready(decisions) ? decisions.decisions.find((d) => d.kind === "gate_passed" || d.kind === "promoted") : undefined;
  const features = config?.feature_set ?? lastGate?.features ?? "v2";
  const degraded = !!site?.degraded;

  let head = "Loading…";
  if (site) {
    if (!version) head = "No model is serving yet. Elia's day-ahead forecast is served instead.";
    else if (degraded) head = `Model ${versionLabel(version)} is unavailable. Elia's day-ahead forecast is served instead.`;
    else head = `Model ${versionLabel(version)} is serving.`;
  }
  const kpis = [
    { h: "Version", v: versionLabel(version ?? null), s: degraded ? "champion, not serving" : version ? "champion" : "none registered yet" },
    { h: "Feature set", v: features, s: FEATURE_TEXT[features] ?? "" },
    { h: "Training data", v: "10 years", s: "of target days" },
    { h: "Boosters", v: `3 × ${config?.num_boost_round ?? 400}`, s: "rounds, fixed seed" },
  ];
  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" data-testid="headline">
          {head}
        </h1>
        <p className="lead" style={{ maxWidth: 820 }}>
          LightGBM with one booster per quantile, on calendar and load-lag features{features === "v2" ? " and the day-ahead temperature forecast" : ""}. P10 and P90 are moved
          out on the last 28 training days until the interval covers 80% of them.
        </p>
      </div>
      <div className="grid-4 keep">
        {kpis.map((k) => (
          <Blueprint key={k.h} className="kpi">
            <h6>{k.h}</h6>
            <div className="big-num">{k.v}</div>
            <div className="sm muted">{k.s}</div>
          </Blueprint>
        ))}
      </div>
      <div>
        <h3 style={{ margin: "0 0 12px" }}>Which version served, and when</h3>
        {ready(daily) ? <Timeline daily={daily} decisions={ready(decisions) ? decisions : null} serving={version ?? null} /> : <Empty>{daily instanceof Error ? "Not available right now." : "Loading…"}</Empty>}
      </div>
    </>
  );
}
