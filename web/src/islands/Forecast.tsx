import { useMemo, useState } from "react";
import { DayChart } from "../components/DayChart";
import { EChart } from "../components/EChart";
import { Banner, Blueprint, Check, Empty } from "../components/ui";
import { maeStripOption, pastOption } from "../lib/charts";
import { type Decisions, type History, type Windows, paths } from "../lib/data";
import { lifecycleMarks } from "../lib/marks";
import { ready, staleNote, useCompact, useData, useSite } from "../lib/site";
import { dayLabel, degradedNote } from "../lib/text";
import { mw } from "../lib/time";

export const RANGES = ["Tomorrow", "1 d", "3 d", "7 d", "30 d", "90 d", "All"] as const;
export type Range = (typeof RANGES)[number];
type Resolution = "15min" | "hour" | "day";

/** The snapshot holds these; the live API answers the same requests. */
export const RANGE_QUERY: Record<Exclude<Range, "Tomorrow">, [number | null, Resolution]> = {
  "1 d": [1, "15min"],
  "3 d": [3, "15min"],
  "7 d": [7, "15min"],
  "30 d": [30, "hour"],
  "90 d": [90, "day"],
  All: [null, "day"],
};

const RESOLUTION_TEXT: Record<Resolution, string> = {
  "15min": "15-minute values",
  hour: "Hourly means",
  day: "Daily mean and daily peak",
};

const mean = (xs: (number | null)[]) => {
  const k = xs.filter((x): x is number => x != null);
  return k.length ? k.reduce((a, b) => a + b, 0) / k.length : null;
};

export function stripNote(h: History): string {
  const scored = h.days.filter((d) => d.mae != null);
  const live = scored.filter((d) => !d.gridcast?.backtest);
  const back = scored.filter((d) => d.gridcast?.backtest);
  const n = (k: number) => `${k} ${k === 1 ? "day" : "days"}`;
  if (!scored.length) return "No scored days in this range";
  if (back.length && live.length)
    return `Live: mean ${mw(mean(live.map((d) => d.mae)))} MW over ${n(live.length)}. Backtest: ${mw(mean(back.map((d) => d.mae)))} MW over ${n(back.length)}`;
  return `${back.length ? "Backtest mean" : "Mean"} ${mw(mean(scored.map((d) => d.mae)))} MW over ${n(scored.length)}`;
}

function Past({ range, compact }: { range: Exclude<Range, "Tomorrow">; compact: boolean }) {
  const [days, resolution] = RANGE_QUERY[range];
  const history = useData<History>(paths.history(days, resolution));
  const decisions = useData<Decisions>(paths.decisions);
  const [elia, setElia] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const marks = useMemo(
    () => (ready(history) ? lifecycleMarks(history.live_since, ready(decisions) ? decisions.decisions : []) : []),
    [history, decisions],
  );
  const option = useMemo(
    () => (ready(history) && history.timestamps.length ? pastOption({ history, elia, marks, compact, highlight: selected }) : null),
    [history, elia, marks, compact, selected],
  );
  const strip = useMemo(() => (ready(history) ? maeStripOption(history.days, selected) : null), [history, selected]);
  if (history instanceof Error) return <Empty>Measured load for this range is not available.</Empty>;
  if (!ready(history)) return <Empty>Loading…</Empty>;
  if (!history.timestamps.length || !option || !strip) return <Empty>No forecast was scored in this range yet.</Empty>;

  const title = range === "All" ? `Since ${dayLabel(history.start)}` : range === "1 d" ? dayLabel(history.end) : `Last ${days} days`;
  const sub =
    RESOLUTION_TEXT[history.resolution as Resolution] +
    (range === "1 d" ? "" : `, through ${dayLabel(history.end)}`) +
    (history.resolution === "day" ? "" : ", Brussels time");
  const pass = "GridCast forecast scored against measured load from Elia";
  const daily = history.resolution === "day";
  return (
    <div className="stack gap-12">
      {compact ? (
        <div className="stack gap-6">
          <h4 className="chart-title">{title}</h4>
          <div className="small muted">
            {sub}
            <br />
            {pass}
          </div>
        </div>
      ) : (
        <div className="row between baseline gap-20">
          <div className="section-title">
            <h4 className="chart-title">{title}</h4>
            <span className="sm muted">{sub}</span>
          </div>
          <span className="sm muted">{pass}</span>
        </div>
      )}
      <div className="row between wrap gap-12" style={{ minHeight: 24 }}>
        <Check on={elia} onChange={setElia}>
          Compare with Elia's forecast
        </Check>
        <div className="legend">
          <span>
            <i className="sw-line" style={{ height: 3, background: "var(--color-text)" }} />
            Measured load
          </span>
          <span>
            <i className="sw-line" style={{ background: "var(--color-accent-500)" }} />
            GridCast P50
          </span>
          {!daily && (
            <span>
              <i className="sw-band" style={{ background: "var(--color-accent)" }} />
              P10–P90
            </span>
          )}
          {elia && (
            <span>
              <i className="sw-dash" />
              {daily ? "Elia day-ahead, mean and peak" : "Elia day-ahead"}
            </span>
          )}
          {history.days.some((d) => d.gridcast?.backtest) && (
            <span>
              <i className="sw-tint" />
              Backtest
            </span>
          )}
        </div>
      </div>
      <Blueprint className="frame">
        <EChart option={option} height={compact ? 220 : 300} label={`Measured load and GridCast forecast, ${title}`} />
        <div className="row between wrap gap-6 xs muted" style={{ padding: "12px 0 4px" }}>
          <span>Daily MAE, MW</span>
          <span data-testid="strip-note">{stripNote(history)}</span>
        </div>
        <EChart option={strip} height={compact ? 40 : 48} label="Mean absolute error per day" onHover={setSelected} />
        <div style={{ height: 8 }} />
      </Blueprint>
    </div>
  );
}

function Tomorrow({ compact }: { compact: boolean }) {
  const site = useSite();
  const windows = useData<Windows>(paths.windows(3));
  if (!site) return <Empty>Loading…</Empty>;
  const f = site.forecast;
  if (!f) return <Empty>The forecast for tomorrow is not available yet. It is published every morning by the daily run.</Empty>;
  return (
    <div className="stack gap-12">
      {site.stale && !site.degraded && <Banner>{staleNote(site)}</Banner>}
      {f.degraded && <Banner filled>{degradedNote(f)}</Banner>}
      <DayChart
        forecast={f}
        windows={ready(windows) ? windows : null}
        compact={compact}
        footer={
          <div className="json-links" data-testid="json-links">
            <span>The same JSON the API returns:</span>
            <a href="/data/forecasts/tomorrow.json">/data/forecasts/tomorrow.json</a>
            {!f.degraded && <a href="/data/forecasts/tomorrow-elia.json">/data/forecasts/tomorrow-elia.json</a>}
          </div>
        }
      />
    </div>
  );
}

export default function Forecast() {
  const compact = useCompact();
  const [range, setRange] = useState<Range>("Tomorrow");
  return (
    <>
      <div className="stack gap-20 start">
        <h1 className="display md">Forecast and measured load</h1>
        <div className="ranges" role="group" aria-label="Range">
          {RANGES.map((r) => (
            <button key={r} type="button" className="seg-opt" aria-pressed={r === range} onClick={() => setRange(r)}>
              {r}
            </button>
          ))}
        </div>
      </div>
      {range === "Tomorrow" ? <Tomorrow compact={compact} /> : <Past key={range} range={range} compact={compact} />}
    </>
  );
}
