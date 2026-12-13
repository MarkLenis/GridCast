import { useState } from "react";
import { DayChart } from "../components/DayChart";
import { Arrow, Banner, Empty, Seg } from "../components/ui";
import { type Status, type WindowMetrics, type Windows, paths } from "../lib/data";
import { windowTrack } from "../lib/metrics";
import { modeLabel, ready, staleNote, useCompact, useData, useSite } from "../lib/site";
import { dayLabel, degradedNote, windowClock } from "../lib/text";

export const HOURS = [1, 2, 3, 4, 6] as const;
export type Hours = (typeof HOURS)[number];

// One entry per audience (design 3a): at home, curious, data.
const ENTRIES = [
  { href: "/charging", title: "At home", text: "When to run the wash, the charger or the boiler tomorrow." },
  { href: "/forecast", title: "Curious", text: "How each day's load compared with the forecasts, ours and Elia's." },
  { href: "/system/api", title: "Data", text: "Every number on this site as JSON, and the API that serves it." },
];

export default function Home() {
  const site = useSite();
  const compact = useCompact();
  const [hours, setHours] = useState<Hours>(3);
  const windows = useData<Windows>(paths.windows(hours));
  const metrics = useData<WindowMetrics>(paths.windowMetrics(hours));
  const status = useData<Status>(paths.status);
  const forecast = site?.forecast ?? null;
  const best = ready(windows) ? windows.best[0] : null;
  const track = ready(metrics) ? windowTrack(metrics) : [];
  const hits = track.filter((d) => d.hit).length;
  const stale = !!site?.stale && !site.degraded;
  const dateLabel = forecast ? dayLabel(forecast.target_day) : "";

  let headline = <>Tomorrow's forecast is loading.</>;
  if (site && !forecast) headline = <>No forecast for tomorrow yet.</>;
  if (forecast && best) {
    headline = (
      <>
        {stale ? "In the last forecast" : "Tomorrow"}, charge between <span className="teal">{windowClock(best.start, forecast.target_day)}</span> and{" "}
        <span className="teal">{windowClock(best.end, forecast.target_day)}</span>.
      </>
    );
  }

  const facts: string[] = [];
  if (ready(status) && status.unattended_since)
    facts.push(`${status.days_unattended} ${status.days_unattended === 1 ? "day" : "days"} without manual intervention`);
  if (track.length) facts.push(`charging window hit on ${hits} of the last ${track.length} days`);
  const mode = site ? modeLabel(site) : null;

  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" style={{ maxWidth: 900 }} data-testid="headline">
          {headline}
        </h1>
        <p className="lead">The hours of lowest expected grid load tomorrow, the best time to charge.</p>
        <Seg options={HOURS} value={hours} onChange={setHours} label="Charging session length" className="teal-on fill" render={(h) => `${h} h`} />
      </div>

      <div className="stack gap-12">
        {site && stale && <Banner>{staleNote(site)}</Banner>}
        {forecast?.degraded && <Banner filled>{degradedNote(forecast)}</Banner>}
        {forecast ? (
          <DayChart forecast={forecast} windows={ready(windows) ? windows : null} compact={compact} dateLabel={dateLabel} />
        ) : (
          site && <Empty>The forecast for tomorrow is not available yet. It is published every morning by the daily run.</Empty>
        )}
      </div>

      <div className="grid-3">
        {ENTRIES.map((c) => (
          <a key={c.title} className="blueprint card-link" href={c.href}>
            <i className="corner tl" />
            <i className="corner tr" />
            <i className="corner bl" />
            <i className="corner br" />
            <span className="title">
              {c.title}
              <Arrow />
            </span>
            <span className="sm muted">{c.text}</span>
          </a>
        ))}
      </div>

      <a className="status-bar" href="/system" data-testid="status-bar">
        {mode && (
          <span className={`mode ${mode.kind}`}>
            <i />
            <span>{mode.text}</span>
          </span>
        )}
        {facts.length > 0 && <span>· {facts.join(" · ")}</span>}
        <span className="go">How it runs</span>
      </a>
    </>
  );
}
