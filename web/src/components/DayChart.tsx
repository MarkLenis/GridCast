import { type ReactNode, useMemo, useState } from "react";
import { dayOption } from "../lib/charts";
import { type Forecast, type Windows, paths } from "../lib/data";
import { ready, useData } from "../lib/site";
import { chartTitle, dayLabel, passport } from "../lib/text";
import { EChart } from "./EChart";
import { Blueprint, Check } from "./ui";

/** Tomorrow's forecast with its band, the window to charge and the one to avoid. */
export function DayChart({ forecast, windows, compact, dateLabel, footer }: { forecast: Forecast; windows: Windows | null; compact: boolean; dateLabel?: string; footer?: ReactNode }) {
  const [compare, setCompare] = useState(false);
  const canCompare = !forecast.degraded;
  const eliaData = useData<Forecast>(compare && canCompare ? paths.elia : null);
  const elia = compare && canCompare && ready(eliaData) && eliaData.intervals.length === forecast.intervals.length ? eliaData : null;
  const eliaMissing = compare && eliaData instanceof Error;
  const option = useMemo(
    () => dayOption({ forecast, elia, best: windows?.best[0] ?? null, peak: windows?.peak[0] ?? null, compact }),
    [forecast, elia, windows, compact],
  );
  const stroke = forecast.degraded ? "var(--color-neutral-700)" : "var(--color-accent-700)";
  const band = forecast.degraded ? "var(--color-neutral-600)" : "var(--color-accent)";
  const title = chartTitle(forecast);
  const sub = `Expected Belgian grid load, ${dateLabel ?? dayLabel(forecast.target_day)}, Brussels time`;
  return (
    <div className="stack gap-12">
      {compact ? (
        <div className="stack gap-6">
          <h4 className="chart-title">{title}</h4>
          <div className="small muted">
            {sub}
            <br />
            {passport(forecast)}
          </div>
        </div>
      ) : (
        <div className="row between baseline gap-20">
          <div className="section-title">
            <h4 className="chart-title">{title}</h4>
            <span className="sm muted">{sub}</span>
          </div>
          <span className="sm muted">{passport(forecast)}</span>
        </div>
      )}
      <div className="row between wrap gap-12" style={{ minHeight: 24 }}>
        <div>
          {canCompare && (
            <Check on={compare} onChange={setCompare}>
              Compare with Elia's forecast{eliaMissing ? " (not published yet)" : ""}
            </Check>
          )}
        </div>
        <div className="legend">
          <span>
            <i className="sw-line" style={{ background: stroke }} />
            {forecast.degraded ? `${forecast.source === "elia" ? "Elia" : "Naive"} P50` : "GridCast P50"}
          </span>
          <span>
            <i className="sw-band" style={{ background: band }} />
            P10–P90
          </span>
          {elia && (
            <span>
              <i className="sw-dash" />
              Elia day-ahead P50
            </span>
          )}
        </div>
      </div>
      <Blueprint className="frame">
        <div className="reveal">
          <EChart option={option} height={compact ? 230 : 300} label={`${title}, ${sub}`} />
        </div>
        {footer}
      </Blueprint>
    </div>
  );
}
