// Tomorrow's signal: each hour green, amber or red by what is left for conventional plants
// (load forecast minus Elia's wind and solar forecasts), against thirds of the measured
// residual load over the last 28 days. Pure functions of hourly series, so they are testable.
import { type Steps, addDays, brussels } from "./elia";

export type Level = "g" | "a" | "r";
export const LEVELS: Level[] = ["g", "a", "r"];
export const LEVEL_NAME: Record<Level, string> = { g: "Green", a: "Amber", r: "Red" };
export const LEVEL_WHAT: Record<Level, string> = {
  g: "wind and sun cover the most",
  a: "in between",
  r: "conventional plants carry the most",
};
export const WINDOW_DAYS = 28;
/** Session and window lengths the site offers, in hours. */
export const HOURS = [1, 2, 3, 4, 6] as const;
export type Hours = (typeof HOURS)[number];

/** Hourly means of 15-minute steps, by Brussels day and hour: day → 24 values (null where none). */
export function hourly(steps: Steps): Map<string, (number | null)[]> {
  const sums = new Map<string, { s: number; n: number }[]>();
  for (const [t, v] of steps) {
    if (v == null) continue;
    const { day, hour } = brussels(t);
    const row = sums.get(day) ?? Array.from({ length: 24 }, () => ({ s: 0, n: 0 }));
    row[hour].s += v;
    row[hour].n += 1;
    sums.set(day, row);
  }
  const out = new Map<string, (number | null)[]>();
  for (const [day, row] of sums) out.set(day, row.map((x) => (x.n ? x.s / x.n : null)));
  return out;
}

/** Sum of several hourly-by-day series, null where any is missing. */
export function combine(parts: Map<string, (number | null)[]>[], sign: number[]): Map<string, (number | null)[]> {
  const out = new Map<string, (number | null)[]>();
  for (const day of parts[0].keys()) {
    const rows = parts.map((p) => p.get(day));
    if (rows.some((r) => !r)) continue;
    out.set(
      day,
      Array.from({ length: 24 }, (_, h) => {
        const vs = rows.map((r) => r![h]);
        return vs.some((v) => v == null) ? null : vs.reduce((a: number, v, i) => a + sign[i] * v!, 0);
      }),
    );
  }
  return out;
}

export function quantile(sorted: number[], q: number): number {
  const at = (sorted.length - 1) * q;
  const lo = Math.floor(at);
  const hi = Math.ceil(at);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (at - lo);
}

export const levelOf = (v: number, [a, b]: [number, number]): Level => (v < a ? "g" : v > b ? "r" : "a");

export interface Thresholds {
  q: [number, number];
  typical: number; // green hours on an average day of the window
  days: number;
}

/** Thirds of the hourly measured residual load over the last 28 complete days before `day`. */
export function thresholds(residual: Map<string, (number | null)[]>, day: string): Thresholds | null {
  const days = [...residual.entries()]
    .filter(([d, r]) => d < day && d >= addDays(day, -WINDOW_DAYS - 1) && r.filter((v) => v != null).length >= 23)
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(-WINDOW_DAYS);
  if (days.length < 7) return null;
  const all = days.flatMap(([, r]) => r.filter((v): v is number => v != null)).sort((a, b) => a - b);
  const q: [number, number] = [quantile(all, 1 / 3), quantile(all, 2 / 3)];
  const green = days.reduce((n, [, r]) => n + r.filter((v) => v != null && levelOf(v, q) === "g").length, 0);
  return { q, typical: Math.round(green / days.length), days: days.length };
}

export interface Hour {
  hour: number;
  load: number | null;
  offshore: number | null;
  onshore: number | null;
  solar: number | null;
  residual: number | null;
  level: Level | null; // null: no hour (spring clock change) or no wind and solar forecast
}

export interface DaySignal {
  day: string;
  hours: Hour[];
  counts: Record<Level, number>;
  renewables: boolean; // wind and solar forecasts were there
}

/** Rate one day's hours. Without wind or solar the hours carry load only and no level. */
export function rate(
  day: string,
  load: (number | null)[],
  offshore: (number | null)[] | undefined,
  onshore: (number | null)[] | undefined,
  solar: (number | null)[] | undefined,
  t: Thresholds | null,
): DaySignal {
  const renewables = !!(offshore && onshore && solar && t) && offshore.some((v) => v != null) && solar.some((v) => v != null);
  const hours = load.map((l, hour) => {
    const off = offshore?.[hour] ?? null;
    const on = onshore?.[hour] ?? null;
    const sol = solar?.[hour] ?? null;
    const residual = renewables && l != null && off != null && on != null && sol != null ? l - off - on - sol : null;
    return { hour, load: l, offshore: off, onshore: on, solar: sol, residual, level: residual != null && t ? levelOf(residual, t.q) : null };
  });
  const counts = { g: 0, a: 0, r: 0 };
  for (const h of hours) if (h.level) counts[h.level] += 1;
  return { day, hours, counts, renewables };
}

/** Start hour of the n-hour block with the least of `value`, or null. */
export function bestBlock(values: (number | null)[], n: number): number | null {
  let best: number | null = null;
  let low = Infinity;
  for (let h = 0; h + n <= values.length; h++) {
    const block = values.slice(h, h + n);
    if (block.some((v) => v == null)) continue;
    const s = block.reduce((a: number, v) => a + v!, 0);
    if (s < low) {
      low = s;
      best = h;
    }
  }
  return best;
}

/** Share of demand covered by wind and sun over hours [start, start+n). */
export function cover(s: DaySignal, start: number, n: number): number | null {
  const hs = s.hours.slice(start, start + n);
  const load = hs.reduce((a, h) => a + (h.load ?? 0), 0);
  const ren = hs.reduce((a, h) => a + (h.offshore ?? 0) + (h.onshore ?? 0) + (h.solar ?? 0), 0);
  return load > 0 ? ren / load : null;
}

/** The fixed rule: midday in summer (April to September), night in winter. */
export function seasonalStart(day: string, n: number): number {
  const month = Number(day.slice(5, 7));
  return month >= 4 && month <= 9 ? Math.max(0, Math.min(24 - n, 13 - Math.floor(n / 2))) : Math.max(0, Math.min(24 - n, 1));
}

export interface TrackDay {
  day: string;
  signal: number | null; // capture 0..1 of the window each rule chose
  yesterday: number | null;
  seasonal: number | null;
}

/** How much of the possible CO2 saving each rule's n-hour window captured on a day:
 * (day mean − window mean) / (day mean − best window mean), from measured intensity. */
export function capture(co2: (number | null)[], start: number | null, n: number): number | null {
  if (start == null || co2.some((v) => v == null)) return null;
  const c = co2 as number[];
  const mean = c.reduce((a, b) => a + b, 0) / c.length;
  const best = bestBlock(c, n);
  if (best == null) return null;
  const w = (s: number) => c.slice(s, s + n).reduce((a, b) => a + b, 0) / n;
  const span = mean - w(best);
  return span > 0 ? (mean - w(start)) / span : null;
}

/** Track record of the signal against two simple rules over past days with forecasts and CO2. */
export function track(
  days: string[],
  forecastResidual: Map<string, (number | null)[]>,
  measuredResidual: Map<string, (number | null)[]>,
  co2: Map<string, (number | null)[]>,
  n: number,
): { days: TrackDay[]; signal: number | null; yesterday: number | null; seasonal: number | null } {
  const out: TrackDay[] = [];
  for (const day of days) {
    const c = co2.get(day);
    const f = forecastResidual.get(day);
    if (!c || !f || c.filter((v) => v != null).length < 24) continue;
    const prev = measuredResidual.get(addDays(day, -1));
    out.push({
      day,
      signal: capture(c, bestBlock(f, n), n),
      yesterday: capture(c, prev ? bestBlock(prev, n) : null, n),
      seasonal: capture(c, seasonalStart(day, n), n),
    });
  }
  const avg = (k: keyof Omit<TrackDay, "day">) => {
    const v = out.map((d) => d[k]).filter((x): x is number => x != null);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  return { days: out, signal: avg("signal"), yesterday: avg("yesterday"), seasonal: avg("seasonal") };
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** "Tomorrow: 10 green hours" */
export function verdict(s: DaySignal | null, stale: boolean): string {
  if (!s) return "Tomorrow's signal is not issued yet";
  if (!s.renewables) return "No signal for tomorrow yet";
  const g = s.counts.g;
  return `${stale ? "Last signal" : "Tomorrow"}: ${g ? plural(g, "green hour", "green hours") : "no green hours"}`;
}

export function verdictNote(s: DaySignal | null, t: Thresholds | null): string {
  if (!s) return "It is issued every morning once the load forecast is in.";
  if (!s.renewables || !t)
    return "Elia's wind and solar forecasts for tomorrow could not be loaded. Until they are, only the load forecast is shown.";
  const g = s.counts.g;
  if (g === 0) return `Wind and sun stay low all day. A typical day in the last four weeks had ${t.typical} green hours.`;
  const diff = g - t.typical;
  if (diff === 0) return "The same as a typical day in the last four weeks.";
  return `${Math.abs(diff)} ${diff > 0 ? "more" : "fewer"} than a typical day in the last four weeks, which had ${t.typical}.`;
}

/** "00:00–03:00, 22:00–24:00" for the hours at a level. */
export function runs(s: DaySignal, level: Level): string {
  const out: string[] = [];
  let start: number | null = null;
  const p = (h: number) => `${String(h).padStart(2, "0")}:00`;
  for (let h = 0; h <= 24; h++) {
    if (h < 24 && s.hours[h]?.level === level) start ??= h;
    else if (start != null) {
      out.push(`${p(start)}–${p(h)}`);
      start = null;
    }
  }
  return out.join(", ");
}
