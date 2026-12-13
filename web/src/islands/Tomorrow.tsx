import { useMemo, useState } from "react";
import { EChart } from "../components/EChart";
import { Fresh, HourStrip, Swatch, cellsOf } from "../components/signal";
import { Banner, Blueprint, Empty, Seg } from "../components/ui";
import { addDays } from "../lib/elia";
import { type DaySignal, HOURS, type Hours, LEVELS, LEVEL_NAME, LEVEL_WHAT, bestBlock, cover, runs, track, verdict, verdictNote } from "../lib/signal";
import { staleNote, useCompact } from "../lib/site";
import { C, FONT_BODY } from "../lib/theme";
import { degradedNote, dayLabel } from "../lib/text";
import { mw, shortDate, stamp, versionLabel } from "../lib/time";
import { type TomorrowData, useTomorrow } from "../lib/tomorrow";

const P2 = (h: number) => `${String(h).padStart(2, "0")}:00`;


/** Hour by hour: load forecast over offshore, onshore and solar forecasts, and what is left. */
function hourOption(s: DaySignal, compact: boolean) {
  const x = s.hours.map((h) => P2(h.hour));
  const area = (name: string, color: string, values: (number | null)[]) => ({
    name,
    type: "line",
    stack: "ren",
    data: values,
    symbol: "none",
    lineStyle: { width: 0 },
    areaStyle: { color, opacity: 1 },
    z: 1,
  });
  const series: unknown[] = [];
  if (s.renewables) {
    series.push(
      area("Offshore wind", C.fuelOffshore, s.hours.map((h) => h.offshore)),
      area("Onshore wind", C.fuelOnshore, s.hours.map((h) => h.onshore)),
      area("Solar", C.fuelSolar, s.hours.map((h) => h.solar)),
      { name: "Left for conventional plants", type: "line", data: s.hours.map((h) => h.residual), symbol: "none", lineStyle: { color: C.text, width: 1.25, type: [4, 3] }, z: 3 },
    );
  }
  series.push({ name: "Load forecast", type: "line", data: s.hours.map((h) => h.load), symbol: "none", lineStyle: { color: C.accent700, width: 2 }, z: 4 });
  const max = Math.max(...s.hours.map((h) => h.load ?? 0), 1);
  const top = Math.ceil(max / 4_000) * 4_000;
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 30, bottom: 24 },
    xAxis: { type: "category", data: x, boundaryGap: true, axisLine: { lineStyle: { color: C.divider } }, axisTick: { show: false }, axisLabel: { color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, interval: compact ? 5 : 2 } },
    yAxis: {
      type: "value",
      min: 0,
      max: top,
      interval: top / (compact ? 2 : 3),
      axisLabel: { inside: true, verticalAlign: "bottom", color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, backgroundColor: C.bg, padding: [0, 4, 1, 4], formatter: (v: number) => (v === top ? `${mw(v)} MW` : mw(v)) },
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
        const h = s.hours[items[0]?.dataIndex ?? 0];
        const rows = [`<b>${P2(h.hour)}–${P2(h.hour + 1)}</b>`, `Load ${mw(h.load)} MW`];
        if (s.renewables) rows.push(`Wind ${mw((h.offshore ?? 0) + (h.onshore ?? 0))} MW`, `Solar ${mw(h.solar)} MW`, `Left ${mw(h.residual)} MW`);
        return rows.join("<br>");
      },
    },
    series,
  };
}

function Verdict({ d, compact }: { d: TomorrowData; compact: boolean }) {
  const s = d.signal;
  const stale = d.site.stale && !d.site.degraded;
  return (
    <Blueprint className="verdict">
      <div className="stack gap-12 grow">
        <span className="kicker">Verdict{d.day ? ` · ${dayLabel(d.day)}` : ""}</span>
        <h1 className="display md" data-testid="verdict">
          {verdict(s, stale)}
        </h1>
        <p className="lead">{verdictNote(s, d.thresholds)}</p>
      </div>
      {!compact || s?.renewables ? (
        <div className="verdict-legend">
          {LEVELS.map((l) => (
            <div key={l} className="row gap-12">
              <Swatch level={l} />
              <div className="grow">
                <div>{LEVEL_NAME[l]}</div>
                <div className="small muted">{LEVEL_WHAT[l]}</div>
              </div>
              <span className="h-num">{s?.renewables ? s.counts[l] : "–"}</span>
            </div>
          ))}
        </div>
      ) : null}
    </Blueprint>
  );
}

function TrackRecord({ d, hours }: { d: TomorrowData; hours: Hours }) {
  const today = d.day ? addDays(d.day, -1) : null;
  const t = useMemo(() => {
    if (!today) return null;
    const days = Array.from({ length: 30 }, (_, i) => addDays(today, -30 + i));
    return track(days, d.forecastResidual, d.measuredResidual, d.co2, hours);
  }, [d, today, hours]);
  if (!t || !t.days.length) return <Empty>Not enough days with forecasts and measured carbon intensity yet.</Empty>;
  const rules = [
    { label: "GridCast signal", v: t.signal, own: true },
    { label: "Same hours as yesterday", v: t.yesterday, own: false },
    { label: "Midday in summer, night in winter", v: t.seasonal, own: false },
  ];
  const last = t.days[t.days.length - 1].day;
  return (
    <div className="stack gap-16">
      {rules.map((r) => (
        <div key={r.label} className="stack gap-4">
          <div className="row between baseline">
            <span style={{ fontWeight: r.own ? 500 : 400 }}>{r.label}</span>
            <span className="h-num" style={{ fontSize: 25 }}>
              {r.v == null ? "–" : `${Math.round(r.v * 100)}%`}
            </span>
          </div>
          <div className="meter">
            <i style={{ width: `${Math.max(0, Math.min(1, r.v ?? 0)) * 100}%`, background: r.own ? "var(--color-accent-700)" : "var(--color-neutral-300)" }} />
          </div>
        </div>
      ))}
      <span className="small muted">
        Share of the possible CO₂ saving each rule's {hours}-hour window captured, over {t.days.length} days. Data through {shortDate(`${last}T12:00:00Z`)}.
      </span>
    </div>
  );
}

function YesterdayCheck({ d, compact }: { d: TomorrowData; compact: boolean }) {
  const day = [...d.co2.keys()].filter((k) => (d.co2.get(k) ?? []).filter((v) => v != null).length >= 24).sort().pop();
  if (!day) return <Empty>Elia's measured carbon intensity could not be loaded.</Empty>;
  const ci = d.co2.get(day)!;
  const s = d.levelsOf(day);
  const cells = cellsOf(s);
  const of = (l: string) => {
    const v = ci.filter((x, h) => x != null && s?.hours[h]?.level === l) as number[];
    return v.length ? Math.round(v.reduce((a, b) => a + b, 0) / v.length) : null;
  };
  const top = Math.max(...(ci.filter((v) => v != null) as number[]), 1);
  const g = of("g");
  const r = of("r");
  return (
    <div className="stack gap-8">
      <div className="row between baseline wrap gap-8">
        <h3 style={{ margin: 0 }}>Yesterday's check</h3>
        <span className="small muted">{shortDate(`${day}T12:00:00Z`)} · measured carbon intensity</span>
      </div>
      <span className="small muted">{Math.round(top)} g CO₂/kWh</span>
      <div className="ci-bars">
        {ci.map((v, h) => (
          <i key={h} style={{ height: `${((v ?? 0) / top) * 100}%` }} title={`${P2(h)} ${v == null ? "–" : Math.round(v)} g`} />
        ))}
      </div>
      <HourStrip cells={cells} compact letters={false} />
      {s?.renewables && (
        <span className="sm">
          {g != null ? `Green hours averaged ${g} g CO₂/kWh` : "There were no green hours"}
          {r != null ? `, red hours ${r}.` : ". There were no red hours."}
        </span>
      )}
      {!compact && null}
    </div>
  );
}

export default function Tomorrow() {
  const d = useTomorrow();
  const compact = useCompact();
  const [hours, setHours] = useState<Hours>(3);
  const s = d?.signal ?? null;
  const option = useMemo(() => (s ? hourOption(s, compact) : null), [s, compact]);
  if (!d) return <Empty>Loading…</Empty>;
  const site = d.site;
  const stale = site.stale && !site.degraded;
  const values = s ? s.hours.map((h) => (s.renewables ? h.residual : h.load)) : [];
  const best = s ? bestBlock(values, hours) : null;
  const share = s && best != null && s.renewables ? cover(s, best, hours) : null;
  const f = site.forecast;
  const loadSource = f && !f.degraded ? `GridCast model ${versionLabel(f.model_version)}` : f ? `${f.source === "elia" ? "Elia day-ahead" : "naive baseline"} (GridCast model unavailable)` : "–";

  return (
    <>
      {stale && <Banner>{staleNote(site)}</Banner>}
      {f?.degraded && <Banner filled>{degradedNote(f)}</Banner>}
      <Verdict d={d} compact={compact} />

      {s && option && (
        <section className="stack gap-12">
          <div className="row between baseline wrap gap-12">
            <div className="section-title">
              <h3 className="chart-title" style={{ fontSize: 25 }}>
                Hour by hour
              </h3>
              <span className="sm muted">Brussels time</span>
            </div>
            <Fresh state={d.eliaError ? "missing" : "fresh"}>{f?.issued_at ? `Issued ${stamp(f.issued_at)}` : "Not issued"}</Fresh>
          </div>
          <div className="legend">
            <span>
              <i className="sw-line" style={{ background: "var(--color-accent-700)" }} />
              Load forecast, {f?.degraded ? "Elia" : "GridCast"} P50
            </span>
            {s.renewables && (
              <>
                <span>
                  <i className="sw-sq" style={{ background: "var(--color-fuel-offshore)" }} />
                  Offshore wind forecast
                </span>
                <span>
                  <i className="sw-sq" style={{ background: "var(--color-fuel-onshore)" }} />
                  Onshore wind forecast
                </span>
                <span>
                  <i className="sw-sq" style={{ background: "var(--color-fuel-solar)" }} />
                  Solar forecast
                </span>
                <span>
                  <i className="sw-dash" style={{ borderColor: "var(--color-text)" }} />
                  Left for conventional plants
                </span>
              </>
            )}
          </div>
          <Blueprint className="frame">
            <div style={{ paddingTop: 30 }}>
              <HourStrip cells={cellsOf(s)} compact={compact} best={best != null ? { start: best, n: hours, label: `Best ${hours} h` } : null} />
            </div>
            <EChart option={option} height={compact ? 220 : 260} label="Load, wind and solar forecasts by hour" />
          </Blueprint>
          {!s.renewables && <span className="small muted">Elia's wind and solar forecasts could not be loaded: only the load forecast is shown.</span>}
        </section>
      )}

      {s && (
        <section className="best-window">
          <div className="stack gap-12">
            <h3 style={{ margin: 0, fontSize: 25 }}>Best window*</h3>
            <Seg options={HOURS} value={hours} onChange={setHours} label="Window length" className="fill" render={(h) => `${h} h`} />
          </div>
          <span className="display md" data-testid="best-window" style={{ whiteSpace: "nowrap" }}>
            {best == null ? "–" : `${P2(best)}–${P2(best + hours)}`}
          </span>
          <span className="sm">{s.renewables ? (share != null ? `${Math.round(share * 100)}% of demand from wind and sun` : "") : "Lowest load only: no wind or solar forecast."}</span>
        </section>
      )}

      {!s && <Empty>Tomorrow's load forecast is not available yet. It is published every morning by the daily run.</Empty>}

      <div className="grid-2">
        <section className="stack gap-12">
          <div className="section-title">
            <h3 style={{ margin: 0, fontSize: 25 }}>Track record</h3>
            <span className="sm muted">Last 30 days</span>
          </div>
          <TrackRecord d={d} hours={hours} />
        </section>
        <Blueprint className="kpi">
          <YesterdayCheck d={d} compact={compact} />
        </Blueprint>
      </div>

      <details className="provenance">
        <summary>
          <h4 style={{ display: "inline", margin: 0, fontSize: 20 }}>Provenance</h4>{" "}
          <span className="sm muted">
            {f?.issued_at ? `Issued ${stamp(f.issued_at)}` : "Not issued yet"} · {loadSource}
          </span>
        </summary>
        <dl className="facts">
          <dt>Load forecast</dt>
          <dd>{loadSource}{f?.issued_at ? `, issued ${stamp(f.issued_at)}` : ""}</dd>
          <dt>Wind and solar</dt>
          <dd>Elia day-ahead forecasts published at 11:00, read from Elia Open Data (CC BY 4.0) when this page loads</dd>
          <dt>Thresholds</dt>
          <dd>
            {d.thresholds
              ? `Thirds of hourly measured residual load over the last ${d.thresholds.days} days: below ${mw(d.thresholds.q[0])} MW is green, above ${mw(d.thresholds.q[1])} MW is red`
              : "Not available: measured wind and solar could not be loaded"}
          </dd>
          <dt>Green hours now</dt>
          <dd>{s?.renewables ? runs(s, "g") || "none" : "–"}</dd>
          <dt>Served as</dt>
          <dd>{site.mode === "live" ? "Live" : "Snapshot"}</dd>
        </dl>
      </details>

      <p className="small muted" style={{ margin: 0 }}>
        * Green means greener and easier on the grid, not cheaper. It lowers a bill only on a dynamic contract: see <a href="/tomorrow/prices">Prices</a>.
      </p>
    </>
  );
}
