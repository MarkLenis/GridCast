import { Fresh } from "../components/signal";
import { Blueprint, Empty } from "../components/ui";
import { BORDERS, type Border, type FlowStep, addDays, flows, latest, localDay, netImport } from "../lib/elia";
import { BORDER_MAP, COUNTRY_LABEL, COUNTRY_PATHS, LINKS } from "../lib/geo";
import { mw } from "../lib/time";
import { useAsync } from "../lib/tomorrow";
import { asOf, behind, lateness } from "./Now";

const SCALE = 3_000; // MW, the same for every border's bars
const CODE: Record<Border, string> = { France: "FR", Netherlands: "NL", Germany: "DE", Luxembourg: "LU", "United Kingdom": "GB" };

async function loadFlows(): Promise<FlowStep[]> {
  const today = localDay(0);
  return flows(addDays(today, -1), addDays(today, 1));
}

/** Hourly means of the last 24 hours, per border. */
function lastDay(steps: FlowStep[], border: Border): (number | null)[] {
  const end = steps.length ? new Date(steps[steps.length - 1].t).getTime() : Date.now();
  const out: { s: number; n: number }[] = Array.from({ length: 24 }, () => ({ s: 0, n: 0 }));
  for (const st of steps) {
    const age = (end - new Date(st.t).getTime()) / 3_600_000;
    const v = st.import[border];
    if (age < 0 || age >= 24 || v == null) continue;
    const i = 23 - Math.floor(age);
    out[i].s += v;
    out[i].n += 1;
  }
  return out.map((x) => (x.n ? x.s / x.n : null));
}

function Arrow({ from, to, imp }: { from: [number, number]; to: [number, number]; imp: boolean }) {
  const [a, b] = imp ? [from, to] : [to, from];
  const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
  const head = (d: number) => `${b[0] - 10 * Math.cos(ang + d)},${b[1] - 10 * Math.sin(ang + d)}`;
  const color = imp ? "var(--color-accent-700)" : "var(--color-text)";
  return (
    <g stroke={color} strokeWidth={2} fill="none" strokeLinecap="round">
      <line x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} />
      <polyline points={`${head(0.45)} ${b[0]},${b[1]} ${head(-0.45)}`} />
    </g>
  );
}

export default function Borders() {
  const data = useAsync(loadFlows, []);
  if (data == null) return <Empty>Loading Elia's border flows…</Empty>;
  if (data instanceof Error || !data.length) return <Empty>Elia's border flows could not be loaded. Try again in a few minutes.</Empty>;
  const last = latest(data)!;
  const net = netImport(last);
  const chip = (
    <Fresh state={lateness(last.t, 0.75)} note={behind(last.t)}>
      Elia · {asOf(last.t)}
    </Fresh>
  );
  return (
    <>
      <div className="stack gap-12 start">
        <h1 className="display md" data-testid="headline">
          Belgium is {net >= 0 ? "importing" : "exporting"} {mw(Math.abs(net))} MW on balance.
        </h1>
        {chip}
      </div>

      <div className="borders-layout">
        <Blueprint className="map-frame">
          <svg viewBox={`0 0 ${BORDER_MAP.width} ${BORDER_MAP.height}`} role="img" aria-label="Flows across Belgium's borders">
            {Object.entries(COUNTRY_PATHS).map(([k, d]) => (
              <path key={k} d={d} className={k === "BE" ? "land be" : "land"} />
            ))}
            {BORDERS.map((b) => {
              const v = last.import[b.key];
              if (v == null) return null;
              const [from, to] = LINKS[b.key];
              const [lx, ly] = COUNTRY_LABEL[CODE[b.key]];
              return (
                <g key={b.key}>
                  <Arrow from={from} to={to} imp={v >= 0} />
                  <text x={lx} y={ly} className="name">
                    {b.label}
                  </text>
                  <text x={lx} y={ly + 18}>
                    {v >= 0 ? "import" : "export"} {mw(Math.abs(v))} MW
                  </text>
                </g>
              );
            })}
            <text x={COUNTRY_LABEL.BE[0]} y={COUNTRY_LABEL.BE[1]} className="name be-label">
              Belgium
            </text>
            <text x={COUNTRY_LABEL.BE[0]} y={COUNTRY_LABEL.BE[1] + 18} className="be-label">
              net {net >= 0 ? "import" : "export"} {mw(Math.abs(net))} MW
            </text>
          </svg>
          <span className="map-note">Boundaries: Natural Earth</span>
        </Blueprint>
        <div className="stack gap-12">
          <div className="border-total">
            <div>
              <div className="small">{net >= 0 ? "Net import" : "Net export"}</div>
              <b>Belgium</b>
            </div>
            <span className="h-num" style={{ fontSize: 25 }}>
              {mw(Math.abs(net))} MW
            </span>
          </div>
          {BORDERS.map((b) => {
            const v = last.import[b.key];
            return (
              <Blueprint key={b.key} className="border-row">
                <span className="dir" aria-hidden="true">
                  {v == null ? "·" : v >= 0 ? "↓" : "↑"}
                </span>
                <div className="grow">
                  <div className="small muted">{v == null ? "No value" : v >= 0 ? "Import from" : "Export to"}</div>
                  <b>{b.label}</b>
                </div>
                <span className="h-num" style={{ fontSize: 25 }}>
                  {v == null ? "–" : `${mw(Math.abs(v))} MW`}
                </span>
              </Blueprint>
            );
          })}
        </div>
      </div>

      <section className="stack gap-12">
        <div className="row between baseline wrap gap-12">
          <div className="section-title">
            <h3 style={{ margin: 0, fontSize: 25 }}>Last 24 hours</h3>
            <span className="sm muted">Hourly mean per border, same scale, up to {mw(SCALE)} MW</span>
          </div>
          <div className="legend">
            <span>
              <i className="sw-sq" style={{ background: "var(--color-accent-700)" }} />
              Import, above the line
            </span>
            <span>
              <i className="sw-sq" style={{ border: "1px solid var(--color-text)" }} />
              Export, below the line
            </span>
          </div>
        </div>
        <div className="grid-5">
          {BORDERS.map((b) => {
            const hours = lastDay(data, b.key);
            return (
              <Blueprint key={b.key} className="kpi">
                <div className="stack gap-8">
                  <span>{b.label}</span>
                  <div className="flow-bars" role="img" aria-label={`${b.label}, hourly flow over the last 24 hours`}>
                    {hours.map((v, i) => (
                      <span key={i}>
                        <em>
                          <i className="up" style={{ height: `${v != null && v > 0 ? Math.min(1, v / SCALE) * 100 : 0}%` }} />
                        </em>
                        <em>
                          <i className="down" style={{ height: `${v != null && v < 0 ? Math.min(1, -v / SCALE) * 100 : 0}%` }} />
                        </em>
                      </span>
                    ))}
                  </div>
                  <div className="row between small muted">
                    <span>−24 h</span>
                    <span>now</span>
                  </div>
                </div>
              </Blueprint>
            );
          })}
        </div>
        {chip}
      </section>
      <span className="small muted">Source: Elia Open Data, CC BY 4.0: physical flow by border (ods160 near real time, ods026 validated).</span>
    </>
  );
}
