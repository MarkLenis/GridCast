import { Blueprint } from "./ui";
import type { Windows } from "../lib/data";
import type { WindowDay } from "../lib/metrics";
import { windowRange } from "../lib/text";
import { dayDate, mw, shortDate } from "../lib/time";

/** Regret bars are drawn up to this many MW; a larger miss is capped. */
export const REGRET_CAP = 100;
const TEAL = "oklch(0.6 0.1 190)";

/** The ranked windows to charge in, or to avoid. */
export function WindowList({ kind, windows, day }: { kind: "best" | "peak"; windows: Windows["best"]; day: string }) {
  return (
    <div>
      <h6 className="win-head">
        <i className="sw-sq" style={{ background: kind === "best" ? TEAL : "oklch(0.68 0.14 70)" }} />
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

/** Did the recommended window land on the actual best one: hit rate, mean regret and a bar per day. */
export function WindowTrack({ track, compact }: { track: WindowDay[]; compact: boolean }) {
  const hits = track.filter((d) => d.hit).length;
  const meanRegret = track.length ? track.reduce((a, d) => a + d.regret, 0) / track.length : null;
  return (
    <div className="track-grid">
      <div className="stack gap-12">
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
                    background: d.hit ? TEAL : "transparent",
                    borderColor: d.hit ? TEAL : "var(--color-text)",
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
              <i className="sw-sq" style={{ background: TEAL }} />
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
  );
}
