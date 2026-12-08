import { useMemo, useState } from "react";
import { EChart } from "../components/EChart";
import { Blueprint, Empty, Seg } from "../components/ui";
import { qualityOption } from "../lib/charts";
import { type DailyMetrics, type Decisions, paths } from "../lib/data";
import { lifecycleMarks } from "../lib/marks";
import { type Agg, type Quality as Q, quality } from "../lib/metrics";
import { ready, useCompact, useData } from "../lib/site";
import { dayDate, mw, pct, shortDate, signed, versionLabel } from "../lib/time";

export const PERIODS = ["7 d", "28 d", "90 d", "All"] as const;
export type Period = (typeof PERIODS)[number];
const PERIOD_DAYS: Record<Period, number | null> = { "7 d": 7, "28 d": 28, "90 d": 90, All: null };

/** The headline says plainly whether the number is live, backtest or both. */
export function headline(q: Q, period: Period): string {
  const days = PERIOD_DAYS[period];
  const n = q.gridcast.days;
  const over = days == null ? `${n} ${n === 1 ? "day" : "days"}` : `the last ${days} days`;
  if (!q.gridcast.days) return "No scored days in this period yet.";
  if (!q.liveDays) return `Backtest error ${mw(q.gridcast.mae)} MW over ${over}.`;
  return `Mean error ${mw(q.gridcast.mae)} MW over ${over}.`;
}

export function periodNote(q: Q, liveSince: string | null): string {
  if (!q.gridcast.days) return "";
  if (!q.backtestDays) return "Every day in this period was forecast live by the daily cycle.";
  const n = `${q.backtestDays} backtest ${q.backtestDays === 1 ? "day" : "days"}`;
  if (!q.liveDays) return `All ${n}: forecasts the model computed after the fact, with only the data it would have had at 09:00 the day before.`;
  return `Includes ${n}${liveSince ? ` from before ${shortDate(dayDate(liveSince))}, when the daily cycle started` : ""}.`;
}

function Row({ label, a, ours, swatch, naive }: { label: string; a: Agg; ours?: boolean; swatch: React.CSSProperties; naive?: boolean }) {
  return (
    <tr>
      <td>
        <span className="row gap-12" style={{ display: "inline-flex", fontWeight: ours ? 500 : 400 }}>
          <i style={{ width: 18, display: "inline-block", ...swatch }} />
          {label}
        </span>
      </td>
      <td className="num" style={{ fontWeight: ours ? 500 : 400 }}>
        {mw(a.mae)}
      </td>
      <td className="num">{mw(a.rmse)}</td>
      <td className="num">{pct(a.coverage)}</td>
      <td className="num">{mw(a.pinball)}</td>
      <td className="num">{naive ? "0.00" : signed(a.skill)}</td>
    </tr>
  );
}

function TypeCard({ title, t }: { title: string; t: Q["byType"]["workday"] }) {
  return (
    <Blueprint className="kpi">
      <h6>{title}</h6>
      <div className="big-num">{t.days ? `${mw(t.m)} MW` : "–"}</div>
      <div className="sm muted">
        Elia {mw(t.e)} · naive {mw(t.n)}
      </div>
      <div className="small muted" style={{ marginTop: 6 }}>
        {t.days ? `${t.days} ${t.days === 1 ? "day" : "days"}` : "none in this period"}
      </div>
    </Blueprint>
  );
}

export default function Quality() {
  const compact = useCompact();
  const [period, setPeriod] = useState<Period>("28 d");
  const daily = useData<DailyMetrics>(paths.daily);
  const decisions = useData<Decisions>(paths.decisions);
  const q = useMemo(() => {
    if (!ready(daily)) return null;
    const n = PERIOD_DAYS[period];
    return quality(n == null ? daily.days : daily.days.slice(-n));
  }, [daily, period]);
  const marks = useMemo(
    () => (ready(daily) ? lifecycleMarks(daily.live_since, ready(decisions) ? decisions.decisions : []) : []),
    [daily, decisions],
  );
  const option = useMemo(() => (q && q.points.length ? qualityOption(q.points, marks, compact) : null), [q, marks, compact]);

  if (daily instanceof Error) return <Empty>Quality figures are not available right now.</Empty>;
  if (!q) return <Empty>Loading…</Empty>;
  const cov = q.gridcast.coverage;
  const versions = q.versions.map(versionLabel).join(", ");
  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" data-testid="headline">
          {headline(q, period)}
        </h1>
        {q.gridcast.days > 0 && (
          <p className="lead">
            Elia's day-ahead forecast, issued nine hours after ours: {mw(q.elia.mae)} MW. Naive baseline, the same slot a week earlier: {mw(q.naive.mae)} MW.
          </p>
        )}
        <div className="row wrap gap-20" style={{ marginTop: 8 }}>
          <Seg options={PERIODS} value={period} onChange={setPeriod} label="Period" className="fill" />
          <span style={{ fontSize: 15, color: "var(--color-neutral-800)" }} data-testid="period-note">
            {periodNote(q, daily && ready(daily) ? daily.live_since : null)}
          </span>
        </div>
      </div>

      <div className="scroll-x">
        <table className="table">
          <thead>
            <tr>
              <th>Series</th>
              <th className="num">MAE, MW</th>
              <th className="num">RMSE, MW</th>
              <th className="num">P10–P90 coverage</th>
              <th className="num">Pinball, MW</th>
              <th className="num">Skill vs naive</th>
            </tr>
          </thead>
          <tbody>
            <Row label={`GridCast${versions ? ` ${versions}` : ""}`} a={q.gridcast} ours swatch={{ height: 2, background: "var(--color-accent-700)" }} />
            <Row label="Elia day-ahead" a={q.elia} swatch={{ height: 0, borderTop: "1.5px dashed var(--color-neutral-600)" }} />
            <Row label="Naive, same slot a week earlier" a={q.naive} naive swatch={{ height: 1.5, background: "var(--color-neutral-400)" }} />
          </tbody>
        </table>
      </div>

      {option && (
        <div className="stack gap-12">
          <div className="section-title">
            <h4 className="chart-title">Error by day</h4>
            <span className="sm muted">Mean absolute error per day, MW</span>
          </div>
          <div className="legend">
            <span>
              <i className="sw-line" style={{ background: "var(--color-accent-700)" }} />
              GridCast
            </span>
            <span>
              <i className="sw-dash" />
              Elia day-ahead
            </span>
            <span>
              <i className="sw-line" style={{ height: 1.5, background: "var(--color-neutral-400)" }} />
              Naive
            </span>
            {q.backtestDays > 0 && (
              <span>
                <i className="sw-hatch" />
                Backtest
              </span>
            )}
          </div>
          <Blueprint className="frame">
            <EChart option={option} height={compact ? 200 : 240} label="Mean absolute error per day of GridCast, Elia and the naive baseline" />
          </Blueprint>
        </div>
      )}

      <div className="quality-cards">
        <TypeCard title="Weekdays" t={q.byType.workday} />
        <TypeCard title="Weekends" t={q.byType.weekend} />
        <TypeCard title="Public holidays" t={q.byType.holiday} />
        <Blueprint className="kpi">
          <h6>Calibration</h6>
          <div className="big-num">{pct(cov)}</div>
          <div className="sm muted">of measured load fell inside P10–P90</div>
          <div className="calib">
            <i className="allowed" />
            <i className="target" />
            {cov != null && <i className="dot" style={{ left: `${Math.min(100, cov * 100)}%` }} />}
          </div>
          <div className="calib-scale">
            <span style={{ left: 0 }}>0%</span>
            <span style={{ right: 0 }}>target 80%, gate allows 70–90%</span>
          </div>
        </Blueprint>
      </div>
    </>
  );
}
