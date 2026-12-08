import { useState } from "react";
import { DayChart } from "../components/DayChart";
import { Arrow, Banner, Empty, Seg } from "../components/ui";
import { type Status, type WindowMetrics, type Windows, paths } from "../lib/data";
import { windowTrack } from "../lib/metrics";
import { ready, staleNote, useCompact, useData, useSite } from "../lib/site";
import { dayLabel, degradedNote, windowClock } from "../lib/text";

export const HOURS = [1, 2, 3, 4, 6] as const;
export type Hours = (typeof HOURS)[number];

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

  const cards = [
    { href: "/charging", title: "Charging windows", text: "Every window for tomorrow and how the last 14 days went." },
    { href: "/quality", title: "Quality", text: "Our model against Elia's forecast and a naive baseline." },
    {
      href: "/system",
      title: "How it runs",
      text:
        ready(status) && status.unattended_since
          ? `${status.days_unattended} ${status.days_unattended === 1 ? "day" : "days"} without manual intervention. Runs and decisions, logged.`
          : "Runs and decisions, logged.",
    },
  ];

  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" style={{ maxWidth: 900 }} data-testid="headline">
          {headline}
        </h1>
        <p className="lead">Lowest expected grid load tomorrow — the best time to charge EV fleets.</p>
        <div className="row wrap gap-20" style={{ marginTop: 8 }}>
          <Seg options={HOURS} value={hours} onChange={setHours} label="Charging session length" className="teal-on fill" render={(h) => `${h} h`} />
          {track.length > 0 && (
            <span className="muted" style={{ fontSize: compact ? 14 : 15, color: "var(--color-neutral-800)" }}>
              The recommended window overlapped the actual best window on {hits} of the last {track.length} days.
            </span>
          )}
        </div>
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
        {cards.map((c) => (
          <a key={c.href} className="blueprint card-link" href={c.href}>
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
    </>
  );
}
