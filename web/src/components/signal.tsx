import type { ReactNode } from "react";
import { type DaySignal, type Level, LEVEL_NAME } from "../lib/signal";

const P2 = (h: number) => String(h).padStart(2, "0");
const LETTER: Record<Level, string> = { g: "G", a: "A", r: "R" };

/** A cell's state: a level, "u" (no wind or solar forecast: load only), or null (no such hour). */
export type Cell = Level | "u" | null;

/** One swatch of the signal scale: colour plus letter and hatching, so it reads without colour. */
export function Swatch({ level }: { level: Level }) {
  return (
    <span className="swatch">
      <i className={`sig-${level}`} />
      <b className={`sig-${level}-fill`}>{LETTER[level]}</b>
    </span>
  );
}

/** 24 hours of a day in three levels (design 6i "Hour strip"). */
export function HourStrip({ cells, compact = false, letters = true, best }: { cells: Cell[]; compact?: boolean; letters?: boolean; best?: { start: number; n: number; label: string } | null }) {
  return (
    <div className={`hour-strip ${compact ? "compact" : ""}`} role="img" aria-label={describe(cells)}>
      {best && (
        <div className="best-bracket" style={{ left: `${(best.start / 24) * 100}%`, width: `${(best.n / 24) * 100}%` }}>
          {best.label}
        </div>
      )}
      <div className="cells">
        {cells.map((c, h) => (
          <span key={h} className="cell-col">
            <i className={c && c !== "u" ? `sig-${c}` : c === "u" ? "sig-u" : "sig-x"} />
            {letters && !compact && <b className={c && c !== "u" ? `sig-${c}-fill` : ""}>{c && c !== "u" ? LETTER[c] : ""}</b>}
            <span className="hr">{compact ? (h % 6 ? "" : P2(h)) : P2(h)}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

function describe(cells: Cell[]): string {
  const parts = cells.map((c, h) => `${P2(h)}:00 ${c && c !== "u" ? LEVEL_NAME[c] : "no level"}`);
  return `Signal by hour: ${parts.join(", ")}`;
}

/** "Data as of 14:30" next to a block, fresh, late or missing (design 6i "Freshness chip"). */
export function Fresh({ state = "fresh", children, note }: { state?: "fresh" | "late" | "missing"; children: ReactNode; note?: string }) {
  return (
    <span className={`fresh ${state}`} data-fresh={state}>
      <i />
      {children}
      {note && <span className="muted"> · {note}</span>}
    </span>
  );
}

/** Small source line under a block. */
export function Source({ children }: { children: ReactNode }) {
  return <div className="source">{children}</div>;
}

/** Strip cells of a rated day: its levels, or "u" on every hour when wind and solar are missing. */
export const cellsOf = (s: DaySignal | null): Cell[] =>
  s ? s.hours.map((h) => (h.load == null ? null : s.renewables ? h.level : "u")) : Array(24).fill(null);
