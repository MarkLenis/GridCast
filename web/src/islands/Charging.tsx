import { useEffect, useMemo, useState } from "react";
import { EChart } from "../components/EChart";
import { Banner, Blueprint, Empty, Seg } from "../components/ui";
import { dayOption } from "../lib/charts";
import { type WindowMetrics, type Windows, paths } from "../lib/data";
import { windowTrack } from "../lib/metrics";
import { ready, staleNote, useCompact, useData, useSite } from "../lib/site";
import { dayLabel, degradedNote, sampleJson, windowRange } from "../lib/text";
import { dayDate, mw, shortDate, utcOffset } from "../lib/time";
import { HOURS, type Hours } from "../lib/signal";

const SNAPSHOT_FILE = (hours: number) => `/data/charging-windows/tomorrow-${hours}h.json`;

/** Regret bars are drawn up to this many MW; a larger miss is capped. */
export const REGRET_CAP = 100;

export const curlCommand = (origin: string, hours: number, count = 3) =>
  `curl "${origin}/api/v1/charging-windows/tomorrow?hours=${hours}&count=${count}"`;

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(t);
  }, [copied]);
  return (
    <button
      type="button"
      className="btn btn-secondary"
      style={{ flex: "none", minHeight: 44 }}
      onClick={() => {
        navigator.clipboard?.writeText(text).catch(() => undefined);
        setCopied(true);
      }}
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

function WindowList({ kind, windows, day }: { kind: "best" | "peak"; windows: Windows["best"]; day: string }) {
  return (
    <div>
      <h6 className="win-head">
        <i className="sw-sq" style={{ background: kind === "best" ? "oklch(0.6 0.1 190)" : "oklch(0.68 0.14 70)" }} />
        {kind === "best" ? "Charge: lowest expected load" : "Avoid: highest expected load"}
      </h6>
      {windows.map((w, i) => (
        <div key={w.start} className="win-row" data-testid={`${kind}-window`}>
          <span className="muted" style={{ width: 16 }}>
            {i + 1}
          </span>
          <span className="range">{windowRange(w, day)}</span>
          <span>{mw(w.mean_p50_mw)} MW mean</span>
        </div>
      ))}
    </div>
  );
}

export default function Charging() {
  const site = useSite();
  const compact = useCompact();
  const [hours, setHours] = useState<Hours>(3);
  const windows = useData<Windows>(paths.windows(hours));
  const metrics = useData<WindowMetrics>(paths.windowMetrics(hours));
  const forecast = site?.forecast ?? null;
  const track = ready(metrics) ? windowTrack(metrics).slice(-14) : [];
  const hits = track.filter((d) => d.hit).length;
  const meanRegret = track.length ? track.reduce((a, d) => a + d.regret, 0) / track.length : null;
  const option = useMemo(
    () => (forecast && ready(windows) ? dayOption({ forecast, ranked: { best: windows.best, peak: windows.peak }, compact, bare: true }) : null),
    [forecast, windows, compact],
  );
  const [origin, setOrigin] = useState("https://<site>");
  useEffect(() => setOrigin(window.location.origin), []);
  const stale = !!site?.stale && !site.degraded;
  const offset = utcOffset(forecast?.target_day ?? (ready(windows) ? windows.target_day : new Date().toISOString().slice(0, 10)));
  const curl = curlCommand(origin, hours);

  return (
    <>
      <div className="stack gap-20 start">
        <div className="stack gap-16">
          <h1 className="display md" style={{ maxWidth: "none" }}>
            Charging windows{forecast ? ` for ${dayLabel(forecast.target_day)}` : ""}
          </h1>
          <p className="lead">Times are Brussels time ({offset}).</p>
        </div>
        <Seg options={HOURS} value={hours} onChange={setHours} label="Charging session length" className="teal-on fill" render={(h) => `${h} h`} />
      </div>

      <div className="stack gap-20">
        {site && stale && <Banner>{staleNote(site)}</Banner>}
        {forecast?.degraded && <Banner filled>{degradedNote(forecast)}</Banner>}
        {forecast && ready(windows) && option ? (
          <>
            <Blueprint className="frame" style={{ padding: compact ? "10px 12px 4px" : "16px 20px 8px" }}>
              <EChart option={option} height={compact ? 170 : 150} label={`Charging windows of ${hours} h for ${dayLabel(forecast.target_day)}`} />
            </Blueprint>
            <div className="grid-2">
              <WindowList kind="best" windows={windows.best} day={windows.target_day} />
              <WindowList kind="peak" windows={windows.peak} day={windows.target_day} />
            </div>
          </>
        ) : (
          site && <Empty>{windows instanceof Error || !forecast ? "No windows for tomorrow yet: the forecast is not available." : "Loading…"}</Empty>
        )}
      </div>

      <div className="track-grid">
        <div className="stack gap-12">
          <h3 style={{ margin: 0 }}>Last 14 days</h3>
          {track.length ? (
            <div className={compact ? "grid-2" : "stack gap-12"} style={compact ? { gap: 16 } : undefined}>
              <div>
                <div className="h-num">
                  {hits} of {track.length}
                </div>
                <div className="sm muted">days the recommended window overlapped the actual best one by half or more</div>
              </div>
              <div>
                <div className="h-num">{mw(meanRegret)} MW</div>
                <div className="sm muted">mean regret: measured load in the recommended window minus the best window</div>
              </div>
            </div>
          ) : (
            <div className="sm muted">No day has been scored yet.</div>
          )}
        </div>
        {track.length > 0 && (
          <Blueprint style={{ padding: compact ? "14px 12px 10px" : "20px 20px 12px" }}>
            <div className="track" style={{ gridTemplateColumns: `repeat(${track.length}, 1fr)` }}>
              {track.map((d) => (
                <div key={d.day} title={`${shortDate(dayDate(d.day))}${d.backtest ? " · backtest" : ""}: regret ${mw(d.regret)} MW, ${d.hit ? "hit" : "miss"}`}>
                  <span className="xs" style={{ color: "var(--color-neutral-800)", lineHeight: 1, whiteSpace: "nowrap" }}>
                    {mw(d.regret)}
                  </span>
                  <i
                    className={d.backtest ? "bt" : undefined}
                    style={{
                      height: `${Math.max(2, (Math.min(d.regret, REGRET_CAP) / REGRET_CAP) * (compact ? 64 : 80))}px`,
                      background: d.hit ? "oklch(0.6 0.1 190)" : "transparent",
                      borderColor: d.hit ? "oklch(0.6 0.1 190)" : "var(--color-text)",
                    }}
                  />
                </div>
              ))}
            </div>
            <div className="track-labels" style={{ gridTemplateColumns: `repeat(${track.length}, 1fr)` }}>
              {track.map((d, j) => {
                const date = dayDate(d.day);
                const first = j === 0 || date.getUTCDate() === 1;
                const onMobile = j === 0 || j === 7 || j === track.length - 1;
                return (
                  <span key={d.day} className={onMobile ? undefined : "blank-mobile"}>
                    {first || (compact && onMobile) ? shortDate(date) : date.getUTCDate()}
                  </span>
                );
              })}
            </div>
            <div className="legend" style={{ paddingTop: 12 }}>
              <span>Regret per day, MW. Bars are capped at {REGRET_CAP}.</span>
              <span>
                <i className="sw-sq" style={{ background: "oklch(0.6 0.1 190)" }} />
                Hit
              </span>
              <span>
                <i className="sw-sq" style={{ border: "1px solid var(--color-text)" }} />
                Miss
              </span>
              {track.some((d) => d.backtest) && (
                <span>
                  <i className="sw-hatch" />
                  Backtest day
                </span>
              )}
            </div>
          </Blueprint>
        )}
      </div>

      <div className="grid-2">
        <div>
          <h3 style={{ margin: "0 0 10px" }}>For EV fleet operators</h3>
          <p style={{ fontSize: 16, maxWidth: 440 }}>
            A depot that charges overnight can move its sessions into the hours when the Belgian grid is expected to carry the least load. GridCast
            publishes those hours every morning for the next day.
          </p>
          <p style={{ fontSize: 16, maxWidth: 440, margin: 0 }}>
            A charge-management system reads the windows from the API, picks the session length that matches its vehicles and schedules charging inside
            the first window. The <code>degraded</code> flag tells it when the answer did not come from the current model.
          </p>
        </div>
        <Blueprint style={{ padding: compact ? "16px 20px" : "12px 14px" }}>
          <div className="row start gap-12" style={{ marginBottom: 12 }}>
            <code className="curl" data-testid="api-curl">
              {curl}
            </code>
            <CopyButton text={curl} />
          </div>
          <pre className="code" data-testid="api-snippet">
            {ready(windows) ? sampleJson(windows) : "Loading…"}
          </pre>
          <div className="small muted stack gap-4" style={{ marginTop: 12 }}>
            <span>Read-only API. No key is needed: requests go through the site's proxy, which answers 503 while the cluster is off.</span>
            <span>
              The same response is always available as a static snapshot:{" "}
              <a href={SNAPSHOT_FILE(hours)} style={{ overflowWrap: "anywhere" }}>
                <code>{SNAPSHOT_FILE(hours)}</code>
              </a>
            </span>
            <span>Times in the response are UTC. This page shows Brussels time ({offset}).</span>
          </div>
        </Blueprint>
      </div>
    </>
  );
}
