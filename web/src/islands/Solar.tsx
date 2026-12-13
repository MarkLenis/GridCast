import { useEffect, useMemo, useState } from "react";
import { EChart } from "../components/EChart";
import { Fresh } from "../components/signal";
import { Blueprint, Empty } from "../components/ui";
import { PROVINCES, type Region, type Solar as SolarData, addDays, brussels, localDay, solar, solarCapacity } from "../lib/elia";
import { PROVINCE_MAP, PROVINCE_PATHS } from "../lib/geo";
import { useCompact, useSite } from "../lib/site";
import { dayLabel } from "../lib/text";
import { C, FONT_BODY } from "../lib/theme";
import { clock, dowDate, mw } from "../lib/time";
import { useAsync } from "../lib/tomorrow";

const STORE = "gridcast.province";
const NAME = Object.fromEntries(PROVINCES) as Record<string, string>;

interface Step {
  t: string;
  p50: number;
  p10: number | null;
  p90: number | null;
}

/** The day's quarter hours, P50 with its band where Elia gives one. */
export function dayCurve(s: SolarData, day: string): Step[] {
  return [...s.forecast.entries()]
    .filter(([t]) => brussels(t).day === day)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([t, v]) => ({ t, p50: v ?? 0, p10: s.p10.get(t) ?? null, p90: s.p90.get(t) ?? null }));
}

/** The span where output is at least half its peak, and the share of the day's output in it. */
export function bestSpan(curve: Step[]): { start: number; end: number; share: number } | null {
  if (!curve.length) return null;
  const peak = Math.max(...curve.map((c) => c.p50));
  if (peak <= 0) return null;
  const on = curve.map((c) => c.p50 >= peak / 2);
  const start = on.indexOf(true);
  const end = on.lastIndexOf(true) + 1;
  const total = curve.reduce((a, c) => a + c.p50, 0);
  const inside = curve.slice(start, end).reduce((a, c) => a + c.p50, 0);
  return { start, end, share: inside / total };
}

const mwh = (curve: Step[]) => curve.reduce((a, c) => a + c.p50, 0) / 4;

function curveOption(curve: Step[], cap: number | null, span: { start: number; end: number } | null, compact: boolean) {
  const x = curve.map((c) => clock(c.t));
  const peak = Math.max(...curve.map((c) => c.p90 ?? c.p50), 1);
  const top = cap ? Math.max(cap * 0.2, Math.ceil(peak / (cap * 0.2)) * cap * 0.2) : Math.ceil(peak / 100) * 100;
  const iPeak = curve.reduce((b, c, i) => (c.p50 > curve[b].p50 ? i : b), 0);
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 12, bottom: 24 },
    xAxis: { type: "category", data: x, boundaryGap: false, axisLine: { lineStyle: { color: C.divider } }, axisTick: { show: false }, axisLabel: { color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, interval: (i: number) => /^(00|06|12|18):00$/.test(x[i]) } },
    yAxis: {
      type: "value",
      min: 0,
      max: top,
      interval: top / (compact ? 2 : 4),
      axisLabel: {
        inside: true,
        verticalAlign: "bottom",
        color: C.neutral700,
        fontFamily: FONT_BODY,
        fontSize: 13,
        backgroundColor: C.bg,
        padding: [0, 4, 1, 4],
        formatter: (v: number) => (v === 0 ? "0" : cap ? `${Math.round((v / cap) * 100)}% · ${mw(v)} MW` : `${mw(v)} MW`),
      },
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
        const c = curve[items[0]?.dataIndex ?? 0];
        return `${clock(c.t)}<br><b>${mw(c.p50)} MW</b>${c.p10 != null && c.p90 != null ? `<br>P10–P90 ${mw(c.p10)}–${mw(c.p90)}` : ""}`;
      },
    },
    series: [
      { type: "line", data: curve.map((c) => c.p10 ?? c.p50), stack: "band", symbol: "none", lineStyle: { width: 0 }, silent: true, tooltip: { show: false } },
      { type: "line", data: curve.map((c) => (c.p90 ?? c.p50) - (c.p10 ?? c.p50)), stack: "band", symbol: "none", lineStyle: { width: 0 }, areaStyle: { color: C.fuelSolar, opacity: 0.55 }, silent: true, tooltip: { show: false } },
      {
        type: "line",
        data: curve.map((c) => c.p50),
        symbol: "none",
        lineStyle: { color: C.text, width: 2 },
        z: 3,
        markArea: span ? { silent: true, itemStyle: { color: C.accent300, opacity: 0.35 }, label: { show: true, position: "insideTop", color: C.accent700, fontFamily: FONT_BODY, fontSize: 13, formatter: "Best hours" }, data: [[{ xAxis: span.start }, { xAxis: Math.max(span.start, span.end - 1) }]] } : undefined,
        markPoint: { symbol: "rect", symbolSize: 8, itemStyle: { color: C.text }, label: { show: !compact, position: "bottom", distance: 30, color: C.text, fontFamily: FONT_BODY, fontWeight: 500, fontSize: 13, backgroundColor: C.bg, formatter: `Peak ${mw(curve[iPeak].p50)} MW${cap ? ` · ${Math.round((curve[iPeak].p50 / cap) * 100)}% of installed` : ""} · ${x[iPeak]}` }, data: [{ coord: [iPeak, curve[iPeak].p50] }] },
      },
    ],
  };
}

export default function Solar() {
  const site = useSite();
  const compact = useCompact();
  const [region, setRegion] = useState<Region | null>(null);
  useEffect(() => {
    const saved = localStorage.getItem(STORE);
    if (saved && NAME[saved]) setRegion(saved as Region);
  }, []);
  const pick = (r: Region) => {
    setRegion(r);
    try {
      localStorage.setItem(STORE, r);
    } catch {
      // Private mode: the choice lasts for this page only.
    }
  };
  const tomorrow = site?.forecast?.target_day ?? localDay(1);
  const today = addDays(tomorrow, -1);
  const data = useAsync(() => solar(today, addDays(tomorrow, 10), region ?? "Belgium"), [region, tomorrow]);
  const caps = useAsync(() => solarCapacity(tomorrow), [tomorrow]);
  const s = data instanceof Error ? null : data;
  const curve = useMemo(() => (s ? dayCurve(s, tomorrow) : []), [s, tomorrow]);
  const span = bestSpan(curve);
  const cap = s?.capacity ?? null;
  const option = useMemo(() => (curve.length ? curveOption(curve, cap, span, compact) : null), [curve, cap, span, compact]);
  const days = useMemo(() => (s ? Array.from({ length: 10 }, (_, i) => addDays(tomorrow, i)).map((d) => ({ d, v: mwh(dayCurve(s, d)) })).filter((x) => x.v > 0) : []), [s, tomorrow]);
  const name = region ? NAME[region] : "Belgium";
  const peak = curve.length ? curve.reduce((b, c) => (c.p50 > b.p50 ? c : b)) : null;
  const capMap = caps instanceof Error || caps == null ? {} : caps;
  const off = data instanceof Error;

  let headline = "Choose your province to see when panels produce the most tomorrow.";
  if (region && off) headline = `The solar forecast for ${name} is not available right now.`;
  else if (region && span) headline = `Panels in ${name} will produce the most between ${clock(curve[span.start].t)} and ${span.end >= curve.length ? "24:00" : clock(curve[span.end].t)} tomorrow.`;
  const top = Math.max(...days.map((x) => x.v), 1);

  return (
    <>
      <h1 className="display md" data-testid="headline">
        {headline}
      </h1>

      <div className="solar-layout">
        <Blueprint className="map-frame">
          <svg viewBox={`0 0 ${PROVINCE_MAP.width} ${PROVINCE_MAP.height}`} role="group" aria-label="Provinces">
            {PROVINCES.map(([k, label]) => (
              <path key={k} d={PROVINCE_PATHS[k]} className={`land prov ${region === k ? "be" : ""}`} onClick={() => pick(k)} role="button" aria-label={label}>
                <title>{label}</title>
              </path>
            ))}
          </svg>
          <span className="map-note">Boundaries © EuroGeographics</span>
        </Blueprint>
        <div className="province-list" role="listbox" aria-label="Province">
          {PROVINCES.map(([k, label]) => (
            <button key={k} type="button" role="option" aria-selected={region === k} onClick={() => pick(k)}>
              <span>{label}</span>
              <span className="small">{capMap[k] != null ? `${mw(capMap[k])} MW` : ""}</span>
            </button>
          ))}
        </div>
      </div>

      {off ? (
        <Empty>Elia's solar forecast could not be loaded. Try again in a few minutes.</Empty>
      ) : data == null ? (
        <Empty>Loading Elia's solar forecast…</Empty>
      ) : (
        <>
          <section className="stack gap-12">
            <div className="row between baseline wrap gap-12">
              <div className="section-title">
                <h3 style={{ margin: 0, fontSize: 25 }}>Forecast for tomorrow</h3>
                <span className="sm muted">
                  {name}, {dayLabel(tomorrow)}, Brussels time{cap ? ` · ${mw(cap)} MW installed` : ""}
                </span>
              </div>
              <div className="legend">
                <span>
                  <i className="sw-line" style={{ background: "var(--color-text)" }} />
                  P50
                </span>
                <span>
                  <i className="sw-band" style={{ background: "var(--color-fuel-solar)", opacity: 0.8 }} />
                  P10–P90
                </span>
              </div>
            </div>
            {option ? (
              <Blueprint className="frame">
                <EChart option={option} height={compact ? 220 : 260} label={`Solar forecast for ${name} tomorrow`} />
              </Blueprint>
            ) : (
              <Empty>Elia has not published a solar forecast for tomorrow yet.</Empty>
            )}
            <Fresh>Elia day-ahead forecast, published 11:00 the day before</Fresh>
          </section>

          {peak && span && (
            <div className="grid-3">
              <Blueprint className="kpi">
                <span className="kicker">Best hours to use your own power</span>
                <div className="h-num">
                  {clock(curve[span.start].t)}–{span.end >= curve.length ? "24:00" : clock(curve[span.end].t)}
                </div>
                <span className="sm muted">{Math.round(span.share * 100)}% of the day's output falls in these hours</span>
              </Blueprint>
              <Blueprint className="kpi">
                <span className="kicker">Peak</span>
                <div className="h-num">{mw(peak.p50)} MW</div>
                <span className="sm muted">{cap ? `${Math.round((peak.p50 / cap) * 100)}% of installed capacity` : clock(peak.t)}</span>
              </Blueprint>
              <Blueprint className="kpi">
                <span className="kicker">Tomorrow's output*</span>
                <div className="h-num">{mw(mwh(curve))} MWh</div>
                <span className="sm muted">P50, {region ? "whole province" : "whole country"}</span>
              </Blueprint>
            </div>
          )}

          {days.length > 1 && (
            <section className="stack gap-12">
              <div className="section-title">
                <h3 style={{ margin: 0, fontSize: 25 }}>Next {days.length} days</h3>
                <span className="sm muted">Daily output, MWh</span>
              </div>
              <Blueprint className="frame" style={{ padding: 20 }}>
                <div className="day-bars">
                  {days.map((x, i) => (
                    <div key={x.d}>
                      <span className="small">{mw(x.v)}</span>
                      <i className={i === 0 ? "first" : ""} style={{ height: `${(x.v / top) * 100}%` }} />
                      <span className="small muted">{i === 0 || compact ? dowDate(`${x.d}T12:00:00Z`).replace(/ \w+$/, "") : dowDate(`${x.d}T12:00:00Z`).replace(/ \w+$/, "")}</span>
                    </div>
                  ))}
                </div>
              </Blueprint>
            </section>
          )}
        </>
      )}
      <p className="small muted" style={{ margin: 0 }}>
        * A forecast for the whole province, not for one roof. Source: Elia Open Data (ods209), CC BY 4.0.
      </p>
    </>
  );
}
