import { useMemo, useState } from "react";
import { EChart } from "../components/EChart";
import { Fresh, HourStrip, cellsOf } from "../components/signal";
import { Blueprint, Empty, Seg } from "../components/ui";
import { get } from "../lib/data";
import { HOURS, type Hours } from "../lib/signal";
import { useCompact } from "../lib/site";
import { dayLabel } from "../lib/text";
import { C, FONT_BODY } from "../lib/theme";
import { clock, stamp } from "../lib/time";
import { useAsync, useTomorrow } from "../lib/tomorrow";

/** Day-ahead prices for zone BE as the daily snapshot holds them (Energy-Charts). */
export interface Prices {
  day: string;
  zone: string;
  unit: string;
  source: string;
  fetched_at: string;
  timestamps: string[];
  price: (number | null)[];
}

const VAT = 0.06;
const WHICH = ["Today", "Tomorrow"] as const;
type Which = (typeof WHICH)[number];

/** Start index of the cheapest block of `steps` consecutive values, and its mean. */
export function cheapest(price: (number | null)[], steps: number): { start: number; mean: number } | null {
  let best: { start: number; mean: number } | null = null;
  for (let i = 0; i + steps <= price.length; i++) {
    const block = price.slice(i, i + steps);
    if (block.some((v) => v == null)) continue;
    const mean = (block as number[]).reduce((a, b) => a + b, 0) / steps;
    if (!best || mean < best.mean) best = { start: i, mean };
  }
  return best;
}

/** €/MWh on the exchange to c€/kWh on a dynamic contract: coefficient, surcharge, 6 % VAT. */
export const contract = (eurMwh: number, coefficient: number, surcharge: number) => ((eurMwh / 10) * coefficient + surcharge) * (1 + VAT);

const fmt = (v: number, d = 0) => v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

function priceOption(p: Prices, block: { start: number; steps: number } | null, compact: boolean) {
  const x = p.timestamps.map((t) => clock(t));
  const vals = p.price.filter((v): v is number => v != null);
  const hi = Math.max(50, ...vals);
  const lo = Math.min(0, ...vals);
  const top = Math.ceil(hi / 50) * 50;
  const bottom = Math.floor(lo / 50) * 50;
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 30, bottom: 24 },
    xAxis: { type: "category", data: x, axisLine: { lineStyle: { color: C.divider } }, axisTick: { show: false }, axisLabel: { color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, interval: (i: number) => /^(00|06|12|18):00$/.test(x[i]) } },
    yAxis: {
      type: "value",
      min: bottom,
      max: top,
      interval: 50,
      axisLabel: { inside: true, verticalAlign: "bottom", color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13, backgroundColor: C.bg, padding: [0, 4, 1, 4], formatter: (v: number) => (v === top ? `${v} €/MWh` : String(v)) },
      splitLine: { lineStyle: { color: C.divider } },
      z: 5,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: C.bg,
      borderColor: C.neutral700,
      textStyle: { color: C.text, fontFamily: FONT_BODY, fontSize: 13 },
      extraCssText: "border-radius:0;",
      formatter: (items: { dataIndex: number }[]) => {
        const i = items[0]?.dataIndex ?? 0;
        const v = p.price[i];
        return `${x[i]}<br><b>${v == null ? "–" : fmt(v, 2)} €/MWh</b>`;
      },
    },
    series: [
      {
        type: "bar",
        barCategoryGap: compact ? "10%" : "20%",
        data: p.price.map((v, i) => {
          const inBlock = block && i >= block.start && i < block.start + block.steps;
          if (v != null && v < 0) return { value: v, itemStyle: { color: C.sigHigh } };
          return { value: v, itemStyle: { color: inBlock ? C.text : C.accent500 } };
        }),
      },
    ],
  };
}

export default function PricesPage() {
  const compact = useCompact();
  const [which, setWhich] = useState<Which>("Tomorrow");
  const [hours, setHours] = useState<Hours>(3);
  const [coef, setCoef] = useState("1.05");
  const [surcharge, setSurcharge] = useState("1.20");
  const today = useAsync(() => get<Prices>("/v1/prices/today"), []);
  const tomorrow = useAsync(() => get<Prices>("/v1/prices/tomorrow"), []);
  const t = useTomorrow();
  const data = which === "Today" ? today : tomorrow;
  const p = data instanceof Error ? null : data;
  const steps = p ? Math.round(p.timestamps.length / 24) * hours || hours * 4 : hours * 4;
  const block = p ? cheapest(p.price, steps) : null;
  const option = useMemo(() => (p ? priceOption(p, block ? { start: block.start, steps } : null, compact) : null), [p, block?.start, steps, compact]);

  const vals = p ? (p.price.filter((v) => v != null) as number[]) : [];
  const mean = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  const iLo = p ? p.price.indexOf(Math.min(...vals)) : -1;
  const iHi = p ? p.price.indexOf(Math.max(...vals)) : -1;
  const neg = p ? p.price.map((v, i) => (v != null && v < 0 ? i : -1)).filter((i) => i >= 0) : [];
  const end = (i: number) => (p && i >= p.timestamps.length ? "24:00" : p ? clock(p.timestamps[i]) : "");
  const range = block && p ? `${clock(p.timestamps[block.start])}–${end(block.start + steps)}` : "–";
  const k = Number(coef.replace(",", "."));
  const s = Number(surcharge.replace(",", "."));
  const ok = Number.isFinite(k) && Number.isFinite(s);
  const signal = which === "Tomorrow" && t?.signal?.renewables && p && t.day === p.day ? t.signal : null;

  let headline = "Day-ahead prices are loading.";
  if (data instanceof Error) headline = which === "Tomorrow" ? "Tomorrow's prices are not published yet." : "Today's prices are not available.";
  else if (p && block) headline = `${which}, the cheapest ${hours} ${hours === 1 ? "hour is" : "hours are"} ${range}.`;

  return (
    <>
      <div className="stack gap-20 start">
        <h1 className="display md" data-testid="headline">
          {headline}
        </h1>
        <div className="row wrap gap-20">
          <Seg options={WHICH} value={which} onChange={setWhich} label="Day" />
          <span className="row gap-12">
            <span className="sm muted">Block length</span>
            <Seg options={HOURS} value={hours} onChange={setHours} label="Block length" render={(h) => `${h} h`} />
          </span>
        </div>
      </div>

      {data instanceof Error ? (
        <Empty>
          {which === "Tomorrow"
            ? "The exchange publishes tomorrow's prices around 13:15 Brussels time; the site picks them up with the next daily snapshot."
            : "Prices could not be loaded from the snapshot."}
        </Empty>
      ) : !p ? (
        <Empty>Loading…</Empty>
      ) : (
        <>
          <section className="stack gap-12">
            <div className="row between baseline wrap gap-12">
              <div className="section-title">
                <h3 style={{ margin: 0, fontSize: 25 }}>Day-ahead price, zone {p.zone}</h3>
                <span className="sm muted">{dayLabel(p.day)}, Brussels time</span>
              </div>
              <div className="legend">
                <span>
                  <i className="sw-sq" style={{ background: "var(--color-accent-500)" }} />
                  Quarter hour
                </span>
                <span>
                  <i className="sw-sq" style={{ background: "var(--color-text)" }} />
                  Cheapest block
                </span>
                <span>
                  <i className="sw-sq" style={{ background: "var(--color-signal-high)" }} />
                  Price below zero
                </span>
              </div>
            </div>
            <Blueprint className="frame">
              {signal && (
                <div className="stack gap-4" style={{ marginBottom: 8 }}>
                  <span className="small muted">Signal</span>
                  <HourStrip cells={cellsOf(signal)} compact={compact} />
                </div>
              )}
              {option && <EChart option={option} height={compact ? 220 : 240} label={`Day-ahead price, ${dayLabel(p.day)}`} />}
            </Blueprint>
            <Fresh>Fetched {stamp(p.fetched_at)}</Fresh>
            {neg.length > 0 && (
              <span className="sm">
                Below zero from {clock(p.timestamps[neg[0]])} to {end(neg[neg.length - 1] + 1)}: producers pay to deliver.
              </span>
            )}
          </section>

          <div className="grid-2">
            <div className="stack gap-20">
              <div className="stack gap-4">
                <span className="kicker">Cheapest {hours} h</span>
                <span className="display md" style={{ whiteSpace: "nowrap" }}>
                  {range}
                </span>
                <span>mean {block ? fmt(block.mean) : "–"} €/MWh</span>
              </div>
              <div className="grid-2">
                <div className="stack gap-4">
                  <span className="kicker">Day mean</span>
                  <span className="h-num">{mean == null ? "–" : fmt(mean)} €/MWh</span>
                </div>
                <div className="stack gap-4">
                  <span className="kicker">Lowest and highest</span>
                  <span className="h-num">
                    {fmt(vals[iLo] ?? Math.min(...vals))} to {fmt(Math.max(...vals))}
                  </span>
                  <span className="sm muted">
                    at {iLo >= 0 ? clock(p.timestamps[iLo]) : "–"} and {iHi >= 0 ? clock(p.timestamps[iHi]) : "–"}
                  </span>
                </div>
              </div>
            </div>
            <Blueprint className="kpi">
              <div className="stack gap-12">
                <h3 style={{ margin: 0 }}>My contract</h3>
                <span className="small muted">On a dynamic contract the supplier bills the exchange price times a coefficient, plus a surcharge, plus 6 % VAT.</span>
                <div className="contract-fields">
                  <label>
                    <span className="small">Coefficient</span>
                    <input className="input" inputMode="decimal" value={coef} onChange={(e) => setCoef(e.target.value)} />
                  </label>
                  <label>
                    <span className="small">Surcharge, c€/kWh</span>
                    <input className="input" inputMode="decimal" value={surcharge} onChange={(e) => setSurcharge(e.target.value)} />
                  </label>
                  <span className="small vat">VAT 6 %</span>
                </div>
                <div className="grid-2" style={{ borderTop: "1px solid var(--color-divider)", paddingTop: 12 }}>
                  <div>
                    <div className="h-num" data-testid="contract-block">
                      {ok && block ? fmt(contract(block.mean, k, s), 1) : "–"} c€/kWh
                    </div>
                    <span className="sm muted">in the cheapest block</span>
                  </div>
                  <div>
                    <div className="h-num">{ok && mean != null ? fmt(contract(mean, k, s), 1) : "–"} c€/kWh</div>
                    <span className="sm muted">day mean</span>
                  </div>
                </div>
              </div>
            </Blueprint>
          </div>
        </>
      )}
      <span className="sm muted">Prices: Energy-Charts, Bundesnetzagentur | SMARD.de, CC BY 4.0</span>
    </>
  );
}
