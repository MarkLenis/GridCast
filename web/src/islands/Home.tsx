import { useState } from "react";
import { DayChart } from "../components/DayChart";
import { Fresh, HourStrip, Swatch, cellsOf } from "../components/signal";
import { Arrow, Banner, Empty, Seg } from "../components/ui";
import { WindowList } from "../components/Windows";
import { type Status, type WindowMetrics, type Windows, paths } from "../lib/data";
import { windowTrack } from "../lib/metrics";
import { ready, staleNote, useCompact, useData, useSite } from "../lib/site";
import { HOURS, type Hours, LEVELS, LEVEL_NAME } from "../lib/signal";
import { dayLabel, degradedNote, windowClock } from "../lib/text";
import { useTomorrow } from "../lib/tomorrow";

// One entry per other section of the site: how good the model is, how it runs, how to use it.
const ENTRIES = [
  { href: "/quality", title: "Quality", text: "How close the forecast came to measured load, against Elia and a naive baseline." },
  { href: "/pipeline", title: "Pipeline", text: "How the model is retrained in Azure ML, gated and served on AKS." },
  { href: "/developers", title: "API", text: "Read the charging windows from a fleet's own system, or download the data." },
];

export default function Home() {
  const site = useSite();
  const compact = useCompact();
  const [hours, setHours] = useState<Hours>(3);
  const tomorrow = useTomorrow();
  const signal = tomorrow?.signal?.renewables ? tomorrow.signal : null;
  // Elia's wind and solar can take seconds: hold the strip's place so nothing jumps when it lands.
  const signalLoading = !tomorrow && !!site?.forecast;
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

  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" style={{ maxWidth: 900 }} data-testid="headline">
          {headline}
        </h1>
        <p className="lead">The {hours} hours of lowest expected grid load tomorrow, the best time to charge.</p>
        <Seg options={HOURS} value={hours} onChange={setHours} label="Charging session length" className="teal-on fill" render={(h) => `${h} h`} />
        {tomorrow?.eliaError && forecast && (
          <Fresh state="missing">Elia's wind and solar forecasts could not be loaded: no signal shown</Fresh>
        )}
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

      {(signal || signalLoading) && (
        <div className="blueprint strip-card" data-testid={signal ? "home-strip" : "home-strip-loading"} aria-busy={!signal}>
          <i className="corner tl" />
          <i className="corner tr" />
          <i className="corner bl" />
          <i className="corner br" />
          <span className="strip-head">
            <span className="strip-legend">
              <strong>Tomorrow, hour by hour</strong>
              {signal ? (
                LEVELS.map((l) => (
                  <span key={l}>
                    <Swatch level={l} />
                    {signal.counts[l]} {LEVEL_NAME[l]}
                  </span>
                ))
              ) : (
                <span className="muted">Reading Elia's wind and solar forecasts…</span>
              )}
            </span>
          </span>
          <HourStrip cells={cellsOf(signal)} compact={compact} />
          <span className="sm muted">Green: wind and sun cover the most of the load. Amber: in between. Red: conventional plants carry the most.</span>
        </div>
      )}

      {ready(windows) && windows.best.length > 0 && (
        <div className="grid-2">
          <WindowList kind="best" windows={windows.best} day={windows.target_day} />
          <WindowList kind="peak" windows={windows.peak} day={windows.target_day} />
        </div>
      )}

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

      <a className="status-bar" href="/pipeline" data-testid="status-bar">
        <span>{facts.join(" · ")}</span>
        <span className="go">How it runs</span>
      </a>
    </>
  );
}
