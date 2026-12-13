import { useMemo, useState } from "react";
import { EChart } from "../components/EChart";
import { Fresh } from "../components/signal";
import { Blueprint, Empty, Seg } from "../components/ui";
import { type Scored, addDays, brussels, localDay, solarScores, windScores } from "../lib/elia";
import { useCompact } from "../lib/site";
import { C, FONT_BODY } from "../lib/theme";
import { mw, shortDate } from "../lib/time";
import { useAsync } from "../lib/tomorrow";
import Quality from "./Quality";

const SERIES = ["Load", "Wind", "Solar"] as const;
type Series = (typeof SERIES)[number];
const DAYS = 28;

export interface DayError {
  day: string;
  dayAhead: number | null;
  weekAhead: number | null;
}

/** Mean absolute error per Brussels day of each Elia forecast; solar only over daylight steps. */
export function dailyErrors(steps: Scored[], daylightOnly: boolean): DayError[] {
  const by = new Map<string, { da: number[]; wa: number[] }>();
  for (const s of steps) {
    if (daylightOnly && s.measured <= 0 && (s.dayAhead ?? 0) <= 0) continue;
    const { day } = brussels(s.t);
    const e = by.get(day) ?? { da: [], wa: [] };
    if (s.dayAhead != null) e.da.push(Math.abs(s.dayAhead - s.measured));
    if (s.weekAhead != null) e.wa.push(Math.abs(s.weekAhead - s.measured));
    by.set(day, e);
  }
  const m = (v: number[]) => (v.length ? v.reduce((a, b) => a + b, 0) / v.length : null);
  return [...by.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([day, e]) => ({ day, dayAhead: m(e.da), weekAhead: m(e.wa) }));
}

function errorOption(days: DayError[], week: boolean) {
  const x = days.map((d) => shortDate(`${d.day}T12:00:00Z`));
  const top = Math.max(1, ...days.flatMap((d) => [d.dayAhead ?? 0, week ? (d.weekAhead ?? 0) : 0]));
  const max = Math.ceil(top / 250) * 250;
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 12, bottom: 24 },
    xAxis: { type: "category", data: x, boundaryGap: false, axisLine: { lineStyle: { color: C.divider } }, axisTick: { show: false }, axisLabel: { color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, interval: 6 } },
    yAxis: {
      type: "value",
      min: 0,
      max,
      interval: max / 2,
      axisLabel: { inside: true, verticalAlign: "bottom", color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, backgroundColor: C.bg, padding: [0, 4, 1, 4], formatter: (v: number) => (v === max ? `${mw(v)} MW` : mw(v)) },
      splitLine: { lineStyle: { color: C.divider } },
      z: 5,
    },
    tooltip: { trigger: "axis", backgroundColor: C.bg, borderColor: C.neutral700, textStyle: { color: C.text, fontFamily: FONT_BODY, fontSize: 13 }, extraCssText: "border-radius:0;", valueFormatter: (v: number) => `${mw(v)} MW` },
    series: [
      { name: "Elia day-ahead", type: "line", data: days.map((d) => d.dayAhead), symbol: "none", lineStyle: { color: C.neutral700, width: 1.5, type: [5, 4] } },
      ...(week ? [{ name: "Elia week-ahead", type: "line", data: days.map((d) => d.weekAhead), symbol: "none", lineStyle: { color: C.neutral900, width: 1.5, type: [2, 3] } }] : []),
    ],
  };
}

function Renewables({ series }: { series: "Wind" | "Solar" }) {
  const compact = useCompact();
  const today = localDay(0);
  const data = useAsync(() => (series === "Wind" ? windScores : solarScores)(addDays(today, -DAYS - 3), today), [series, today]);
  const d = data instanceof Error ? null : data;
  const days = useMemo(() => (d ? dailyErrors(d.steps, series === "Solar").slice(-DAYS) : []), [d, series]);
  const week = series === "Wind";
  const option = useMemo(() => (days.length ? errorOption(days, week) : null), [days, week]);
  if (data == null) return <Empty>Loading Elia's {series.toLowerCase()} data…</Empty>;
  if (!d || !days.length) return <Empty>Elia's {series.toLowerCase()} data could not be loaded. Try again in a few minutes.</Empty>;
  const avg = (k: "dayAhead" | "weekAhead") => {
    const v = days.map((x) => x[k]).filter((x): x is number => x != null);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  const da = avg("dayAhead");
  const wa = avg("weekAhead");
  const pc = (v: number | null) => (v != null && d.capacity ? `${((v / d.capacity) * 100).toFixed(1)}%` : "–");
  const name = series.toLowerCase();
  return (
    <>
      <div className="stack gap-12">
        <h1 className="display md" data-testid="headline">
          Elia's day-ahead {name} forecast missed by {mw(da)} MW over the last {days.length} days.
        </h1>
        <p className="lead">
          {pc(da)} of installed capacity.{week ? ` Week-ahead: ${mw(wa)} MW.` : ""}
          {series === "Solar" ? " Daylight hours only." : ""}
        </p>
      </div>
      <table className="table responsive">
        <thead>
          <tr>
            <th>Series</th>
            <th className="num">MAE, MW</th>
            <th className="num">MAE, % of installed capacity</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>
              <i className="sw-line" style={{ background: "var(--color-accent-700)", marginRight: 10, verticalAlign: "middle" }} />
              GridCast model
            </td>
            <td className="num">
              <span className="tag tag-outline">not yet</span>
            </td>
            <td className="num muted">A second model may follow.</td>
          </tr>
          <tr>
            <td>
              <i className="sw-dash" style={{ marginRight: 10, verticalAlign: "middle" }} />
              Elia day-ahead
            </td>
            <td className="num">{mw(da)}</td>
            <td className="num">{pc(da)}</td>
          </tr>
          {week && (
            <tr>
              <td>
                <i className="sw-dash" style={{ borderTopStyle: "dotted", borderColor: "var(--color-neutral-900)", marginRight: 10, verticalAlign: "middle" }} />
                Elia week-ahead
              </td>
              <td className="num">{mw(wa)}</td>
              <td className="num">{pc(wa)}</td>
            </tr>
          )}
        </tbody>
      </table>
      <section className="stack gap-12">
        <div className="section-title">
          <h3 style={{ margin: 0, fontSize: 25 }}>Error by day</h3>
          <span className="sm muted">Mean absolute error per day, MW</span>
        </div>
        <Blueprint className="frame">{option && <EChart option={option} height={compact ? 200 : 220} label={`Daily error of Elia's ${name} forecasts`} />}</Blueprint>
        <Fresh>Data through {shortDate(`${days[days.length - 1].day}T12:00:00Z`)}</Fresh>
      </section>
      <span className="small muted">Source: Elia Open Data, CC BY 4.0 ({series === "Wind" ? "ods031" : "ods209"}).</span>
    </>
  );
}

/** Quality with a series switch: our load model, or Elia's wind and solar forecasts (design 6g). */
export default function QualitySeries() {
  const [series, setSeries] = useState<Series>("Load");
  return (
    <>
      <div className="row">
        <Seg options={SERIES} value={series} onChange={setSeries} label="Series" />
      </div>
      {series === "Load" ? <Quality /> : <Renewables series={series} />}
    </>
  );
}
