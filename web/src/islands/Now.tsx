import { useMemo } from "react";
import { EChart } from "../components/EChart";
import { Fresh } from "../components/signal";
import { Blueprint, Empty } from "../components/ui";
import { FUELS, type Fuel, type MixStep, addDays, co2, flows, generation, latest, load, localDay, netImport } from "../lib/elia";
import { useCompact, useSite } from "../lib/site";
import { C, FONT_BODY } from "../lib/theme";
import { clock, mw, shortDate } from "../lib/time";
import { useAsync } from "../lib/tomorrow";

export const FUEL_COLOR: Record<Fuel, string> = {
  nuclear: "var(--color-fuel-nuclear)",
  gas: "var(--color-fuel-gas)",
  offshore: "var(--color-fuel-offshore)",
  onshore: "var(--color-fuel-onshore)",
  solar: "var(--color-fuel-solar)",
  hydro: "var(--color-fuel-hydro)",
  other: "var(--color-fuel-other)",
  imports: "var(--color-fuel-imports)",
};
const FUEL_HEX: Record<Fuel, string> = {
  nuclear: C.fuelNuclear,
  gas: C.fuelGas,
  offshore: C.fuelOffshore,
  onshore: C.fuelOnshore,
  solar: C.fuelSolar,
  hydro: C.fuelHydro,
  other: C.fuelOther,
  imports: C.fuelImports,
};

/** "45 min behind", "8 h behind". */
export function behind(t: string | null, now = Date.now()): string {
  if (!t) return "";
  const min = Math.max(0, Math.round((now - new Date(t).getTime()) / 60_000) - 15);
  return min < 90 ? `${min} min behind` : `${Math.round(min / 60)} h behind`;
}

/** "as of 22:15", or "as of yesterday 22:15" in Brussels. */
export function asOf(t: string, now = new Date()): string {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date(t));
  const today = localDay(0, now);
  const when = day === today ? "" : day === addDays(today, -1) ? "yesterday " : `${shortDate(t)} `;
  return `as of ${when}${clock(t)}`;
}

/** "", " yesterday" or " on 7 Dec" for an instant, against today in Brussels. */
export function dayWord(t: string, now = new Date()): string {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date(t));
  const today = localDay(0, now);
  return day === today ? "" : day === addDays(today, -1) ? " yesterday" : ` on ${shortDate(t)}`;
}

/** How late a series is against its usual delay: late past twice the usual lag. */
export const lateness = (t: string | null, usualHours: number): "fresh" | "late" | "missing" =>
  !t ? "missing" : (Date.now() - new Date(t).getTime()) / 3_600_000 > usualHours * 2 + 1 ? "late" : "fresh";

/** The mix with imports filled in from border flows at the same step. */
function withImports(mix: MixStep[], imports: Map<string, number>): MixStep[] {
  return mix.map((s) => ({ t: s.t, mw: { ...s.mw, imports: Math.max(0, imports.get(s.t) ?? 0) } }));
}

function mixOption(steps: MixStep[], compact: boolean, end: number) {
  const start = end - 48 * 3_600_000;
  const series = FUELS.map((f) => ({
    name: f.label,
    type: "line",
    stack: "mix",
    symbol: "none",
    lineStyle: { width: 0 },
    areaStyle: { color: FUEL_HEX[f.key], opacity: 1 },
    data: steps.map((s) => [new Date(s.t).getTime(), s.mw[f.key]]),
  }));
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 12, bottom: 24 },
    xAxis: {
      type: "time",
      min: start,
      max: end,
      axisLine: { lineStyle: { color: C.divider } },
      axisTick: { show: false },
      splitLine: { show: false },
      axisLabel: { color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, formatter: (v: number) => (Math.abs(v - end) < 60_000 ? "now" : `−${Math.round((end - v) / 3_600_000)} h`) },
      interval: (compact ? 24 : 12) * 3_600_000,
    },
    yAxis: {
      type: "value",
      min: 0,
      axisLabel: { inside: true, verticalAlign: "bottom", color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, backgroundColor: C.bg, padding: [0, 4, 1, 4], formatter: (v: number) => mw(v) },
      splitLine: { lineStyle: { color: C.divider } },
      z: 5,
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: C.bg,
      borderColor: C.neutral700,
      textStyle: { color: C.text, fontFamily: FONT_BODY, fontSize: 13 },
      extraCssText: "border-radius:0;",
      formatter: (items: { dataIndex: number }[]) => {
        const s = steps[items[0]?.dataIndex ?? 0];
        return [`<b>${clock(s.t)}</b>`, ...FUELS.map((f) => `${f.label} ${mw(s.mw[f.key])} MW`)].join("<br>");
      },
    },
    series,
  };
}

interface NowData {
  mix: MixStep[];
  flowAt: Map<string, number>;
  lastFlow: string | null;
  netNow: number | null;
  load: { t: string; mw: number } | null;
  ci: { day: string; mean: number } | null;
}

async function loadNow(): Promise<NowData> {
  const today = localDay(0);
  const from = addDays(today, -3);
  const to = addDays(today, 1);
  const [mix, fl, ld, ci] = await Promise.all([
    generation(from, to).catch(() => [] as MixStep[]),
    flows(from, to).catch(() => []),
    load(addDays(today, -1), to).catch(() => null),
    co2(addDays(today, -4), today).catch(() => []),
  ]);
  const flowAt = new Map(fl.map((s) => [s.t, netImport(s)]));
  const lastF = latest(fl);
  const loadEntries = ld ? [...ld.entries()].filter(([, v]) => v != null).sort(([a], [b]) => a.localeCompare(b)) : [];
  const lastLoad = loadEntries.length ? loadEntries[loadEntries.length - 1] : null;
  // Mean of the newest complete day of CO2 intensity.
  const byDay = new Map<string, number[]>();
  for (const h of ci) {
    if (h.consumption == null) continue;
    const d = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date(h.t));
    byDay.set(d, [...(byDay.get(d) ?? []), h.consumption]);
  }
  const full = [...byDay.entries()].filter(([, v]) => v.length >= 23).sort(([a], [b]) => a.localeCompare(b)).pop();
  return {
    mix: withImports(mix, flowAt),
    flowAt,
    lastFlow: lastF?.t ?? null,
    netNow: lastF ? netImport(lastF) : null,
    load: lastLoad ? { t: lastLoad[0], mw: lastLoad[1]! } : null,
    ci: full ? { day: full[0], mean: full[1].reduce((a, b) => a + b, 0) / full[1].length } : null,
  };
}

export default function Now() {
  const site = useSite();
  const compact = useCompact();
  const data = useAsync(loadNow, []);
  const now = useMemo(() => Date.now(), []);
  const d = data instanceof Error ? null : data;
  const last = d ? latest(d.mix) : null;
  const total = last ? FUELS.reduce((a, f) => a + last.mw[f.key], 0) : 0;
  const top = last ? FUELS.reduce((a, f) => (last.mw[f.key] > last.mw[a.key] ? f : a), FUELS[0]) : null;
  const option = useMemo(() => (d && d.mix.length ? mixOption(d.mix.filter((s) => new Date(s.t).getTime() >= now - 48 * 3_600_000), compact, now) : null), [d, compact, now]);
  if (data == null) return <Empty>Loading Elia's data…</Empty>;
  if (!d || !last) return <Empty>Elia's generation data could not be loaded. Try again in a few minutes.</Empty>;

  const mixState = lateness(last.t, 9);
  const mixChip = (
    <Fresh state={mixState} note={`${behind(last.t, now)}${mixState === "fresh" ? ", as usual" : ""}`}>
      Elia · {asOf(last.t)}
    </Fresh>
  );
  const ren = last.mw.offshore + last.mw.onshore + last.mw.solar;
  const kpis = [
    { label: "Load", val: d.load ? mw(d.load.mw) : "–", unit: "MW", chip: d.load ? <Fresh state={lateness(d.load.t, 1)} note={behind(d.load.t, now)}>Elia · {asOf(d.load.t)}</Fresh> : <Fresh state="missing">No recent value</Fresh> },
    {
      label: d.netNow != null && d.netNow < 0 ? "Net export" : "Net import",
      val: d.netNow != null ? mw(Math.abs(d.netNow)) : "–",
      unit: "MW",
      chip: d.lastFlow ? <Fresh state={lateness(d.lastFlow, 0.75)} note={behind(d.lastFlow, now)}>Elia · {asOf(d.lastFlow)}</Fresh> : <Fresh state="missing">No recent value</Fresh>,
    },
    { label: "Wind and solar share", val: total ? String(Math.round((ren / total) * 100)) : "–", unit: "%", chip: mixChip },
    {
      label: "Carbon intensity",
      val: d.ci ? String(Math.round(d.ci.mean)) : "–",
      unit: "g CO₂/kWh",
      chip: d.ci ? <Fresh note="published next day">Mean of {shortDate(`${d.ci.day}T12:00:00Z`)}</Fresh> : <Fresh state="missing">No value yet</Fresh>,
    },
  ];

  return (
    <>
      <div className="stack gap-16">
        <h1 className="display md" data-testid="headline">
          {top?.label} {now - new Date(last.t).getTime() < 3_600_000 ? "is" : "was"} Belgium's largest source of electricity at {clock(last.t)}
          {dayWord(last.t)}.
        </h1>
        {site && site.mode === "snapshot" && (
          <div className="status-bar" style={{ cursor: "default" }}>
            <span className="small">Read live from Elia when you opened this page: each block says how old its data is.</span>
          </div>
        )}
      </div>

      <section className="stack gap-12">
        <div className="row between baseline wrap gap-12">
          <h3 style={{ margin: 0, fontSize: 25 }}>Generation mix</h3>
          {mixChip}
        </div>
        <Blueprint className="frame" style={{ padding: 20 }}>
          <div className="mix-bar" role="img" aria-label="Generation by fuel">
            {FUELS.map((f) => (
              <i key={f.key} className={f.key === "imports" ? "hatch" : ""} style={{ flexGrow: last.mw[f.key], background: f.key === "imports" ? undefined : FUEL_COLOR[f.key] }} />
            ))}
          </div>
          <div className="mix-legend">
            {FUELS.map((f) => (
              <div key={f.key}>
                <i className={f.key === "imports" ? "hatch" : ""} style={{ background: f.key === "imports" ? undefined : FUEL_COLOR[f.key] }} />
                <span className="grow">{f.label}</span>
                <span className="sm">{mw(last.mw[f.key])} MW</span>
                <b>{total ? Math.round((last.mw[f.key] / total) * 100) : 0}%</b>
              </div>
            ))}
          </div>
        </Blueprint>
      </section>

      <section className="stack gap-12">
        <div className="row between baseline wrap gap-12">
          <div className="section-title">
            <h3 style={{ margin: 0, fontSize: 25 }}>Last 48 hours</h3>
            <span className="sm muted">MW</span>
          </div>
          {mixChip}
        </div>
        <Blueprint className="frame">{option && <EChart option={option} height={compact ? 220 : 260} label="Generation by fuel, last 48 hours" />}</Blueprint>
      </section>

      <div className="grid-4 keep">
        {kpis.map((k) => (
          <Blueprint key={k.label} className="kpi">
            <div className="stack gap-8">
              <span className="kicker">{k.label}</span>
              <span>
                <span className="h-num">{k.val}</span> <span className="sm">{k.unit}</span>
              </span>
              {k.chip}
            </div>
          </Blueprint>
        ))}
      </div>
      <span className="small muted">Source: Elia Open Data, CC BY 4.0: generation by fuel (ods201), border flows (ods160), load (ods002), CO₂ intensity (ods192).</span>
    </>
  );
}
