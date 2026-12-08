// Quality figures the pages show, derived from /v1/metrics/daily and
// /v1/metrics/charging-windows. "GridCast" is, per day, the forecast the API names
// as ours: live where the daily cycle forecast the day, else backtest.
import type { DayMetrics, WindowMetrics } from "./data";

export interface Agg {
  days: number;
  mae: number | null;
  rmse: number | null;
  coverage: number | null;
  pinball: number | null;
  skill: number | null;
}

export interface DayPoint {
  day: string;
  dayType: string;
  backtest: boolean;
  version: string | null;
  mae: number | null;
  coverage: number | null;
  elia: number | null;
  week: number | null;
  naive: number | null;
}

export interface Quality {
  gridcast: Agg;
  elia: Agg;
  week: Agg;
  naive: Agg;
  points: DayPoint[];
  backtestDays: number;
  liveDays: number;
  versions: string[];
  byType: Record<"workday" | "weekend" | "holiday", { m: number | null; e: number | null; n: number | null; days: number }>;
}

type Score = DayMetrics["series"][number];

const mean = (xs: (number | null | undefined)[]) => {
  const known = xs.filter((x): x is number => x != null && !Number.isNaN(x));
  return known.length ? known.reduce((a, b) => a + b, 0) / known.length : null;
};

export function ours(day: DayMetrics): Score | undefined {
  const ref = day.gridcast;
  return ref ? day.series.find((s) => s.source === ref.source && s.model_version === ref.model_version) : undefined;
}
export const eliaDayAhead = (day: DayMetrics) => day.series.find((s) => s.source === "elia" && s.model_version === "day_ahead");
export const eliaWeekAhead = (day: DayMetrics) => day.series.find((s) => s.source === "elia" && s.model_version === "week_ahead");
export const naive = (day: DayMetrics) => day.series.find((s) => s.source === "naive");

function aggregate(rows: { score: Score | undefined; naive: Score | undefined }[]): Agg {
  const scored = rows.filter((r) => r.score);
  const s = scored.map((r) => r.score!);
  const shared = scored.filter((r) => r.naive);
  const sharedMae = mean(shared.map((r) => r.score!.mae));
  const sharedNaive = mean(shared.map((r) => r.naive!.mae));
  return {
    days: s.length,
    mae: mean(s.map((x) => x.mae)),
    rmse: s.length ? Math.sqrt(mean(s.map((x) => x.rmse * x.rmse))!) : null,
    coverage: mean(s.map((x) => x.coverage)),
    pinball: mean(s.map((x) => x.pinball)),
    skill: sharedMae != null && sharedNaive ? 1 - sharedMae / sharedNaive : null,
  };
}

export function quality(days: DayMetrics[]): Quality {
  const points: DayPoint[] = days.map((d) => {
    const g = ours(d);
    return {
      day: d.day,
      dayType: d.day_type,
      backtest: !!d.gridcast?.backtest,
      version: d.gridcast?.model_version ?? null,
      mae: g?.mae ?? null,
      coverage: g?.coverage ?? null,
      elia: eliaDayAhead(d)?.mae ?? null,
      week: eliaWeekAhead(d)?.mae ?? null,
      naive: naive(d)?.mae ?? null,
    };
  });
  const rows = (pick: (d: DayMetrics) => Score | undefined, keep: (d: DayMetrics) => boolean = () => true) =>
    days.filter(keep).map((d) => ({ score: pick(d), naive: naive(d) }));
  const byType = Object.fromEntries(
    (["workday", "weekend", "holiday"] as const).map((t) => {
      const sel = points.filter((p) => p.dayType === t && p.mae != null);
      return [t, { m: mean(sel.map((p) => p.mae)), e: mean(sel.map((p) => p.elia)), n: mean(sel.map((p) => p.naive)), days: sel.length }];
    }),
  ) as Quality["byType"];
  const withOurs = points.filter((p) => p.mae != null);
  return {
    gridcast: aggregate(rows(ours)),
    elia: aggregate(rows(eliaDayAhead)),
    week: aggregate(rows(eliaWeekAhead)),
    naive: aggregate(rows(naive)),
    points,
    backtestDays: withOurs.filter((p) => p.backtest).length,
    liveDays: withOurs.filter((p) => !p.backtest).length,
    versions: [...new Set(withOurs.map((p) => p.version!).filter(Boolean))],
    byType,
  };
}

export interface WindowDay {
  day: string;
  hit: boolean;
  regret: number;
  backtest: boolean;
}

/** Per measured day, how our recommended window did: live model first, else backtest. */
export function windowTrack(metrics: WindowMetrics): WindowDay[] {
  const byDay = new Map<string, WindowMetrics["days"][number]>();
  for (const d of metrics.days) {
    if (d.source !== "model" && d.source !== "backtest") continue;
    const seen = byDay.get(d.day);
    if (!seen || (seen.source === "backtest" && d.source === "model")) byDay.set(d.day, d);
  }
  return [...byDay.values()]
    .sort((a, b) => a.day.localeCompare(b.day))
    .map((d) => ({ day: d.day, hit: d.hit, regret: d.regret_mw, backtest: d.source === "backtest" }));
}
