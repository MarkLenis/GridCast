import { DayChart } from "../components/DayChart";
import { Fresh, HourStrip, Swatch, cellsOf } from "../components/signal";
import { Arrow, Banner, Empty } from "../components/ui";
import { type Status, type WindowMetrics, type Windows, paths } from "../lib/data";
import { windowTrack } from "../lib/metrics";
import { modeLabel, ready, staleNote, useCompact, useData, useSite } from "../lib/site";
import { LEVELS, LEVEL_NAME, verdict, verdictNote } from "../lib/signal";
import { dayLabel, degradedNote, windowClock } from "../lib/text";
import { useTomorrow } from "../lib/tomorrow";

// One entry per audience (design 3a): at home, curious, data.
const ENTRIES = [
  { href: "/tomorrow", title: "At home", text: "When to run the wash, the charger or the boiler tomorrow." },
  { href: "/now", title: "Curious", text: "What Belgium's electricity is made of right now, and who it trades with." },
  { href: "/data", title: "Data", text: "Download the series and check the forecasts yourself." },
];

export default function Home() {
  const site = useSite();
  const compact = useCompact();
  const hours = 3;
  const tomorrow = useTomorrow();
  const signal = tomorrow?.signal?.renewables ? tomorrow.signal : null;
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
  if (signal) headline = <>{verdict(signal, stale)}.</>;
  else if (forecast && best) {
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
        <p className="lead" data-testid="verdict-note">
          {signal ? verdictNote(signal, tomorrow!.thresholds) : "The hours of lowest expected grid load tomorrow, the best time to charge."}
        </p>
        {signal && (
          <a className="blueprint strip-card" href="/tomorrow" style={{ alignSelf: "stretch", marginTop: 8 }} data-testid="home-strip">
            <i className="corner tl" />
            <i className="corner tr" />
            <i className="corner bl" />
            <i className="corner br" />
            <span className="strip-head">
              <span className="strip-legend">
                {!compact && <span className="muted">{dateLabel} · green: most wind and sun</span>}
                {LEVELS.map((l) => (
                  <span key={l}>
                    <Swatch level={l} />
                    {signal.counts[l]} {LEVEL_NAME[l]}
                  </span>
                ))}
              </span>
              <span className="row gap-6 nowrap" style={{ fontWeight: 500 }}>
                {!compact && "Full signal and best window"}
                <Arrow />
              </span>
            </span>
            <HourStrip cells={cellsOf(signal)} compact={compact} />
          </a>
        )}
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
