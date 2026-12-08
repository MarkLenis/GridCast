import { describe, expect, it } from "vitest";
import type { DayMetrics, WindowMetrics } from "../src/lib/data";
import { quality, windowTrack } from "../src/lib/metrics";
import { headline, periodNote } from "../src/islands/Quality";

const score = (source: string, model_version: string, mae: number, coverage: number | null = 0.8) => ({
  source,
  model_version,
  mae,
  rmse: mae * 1.3,
  coverage,
  pinball: mae / 3,
});

function day(d: string, backtest: boolean, ours: number, dayType = "workday"): DayMetrics {
  const ref = { source: backtest ? "backtest" : "model", model_version: "v2", backtest };
  return {
    day: d,
    day_type: dayType,
    gridcast: ref,
    series: [score(ref.source, "v2", ours), score("elia", "day_ahead", 300), score("naive", "weekly-v1", 500, null)],
  };
}

describe("quality", () => {
  const days = [day("2026-12-01", true, 200), day("2026-12-02", false, 300, "weekend"), day("2026-12-03", false, 250)];
  const q = quality(days);

  it("averages our forecast per day, live and backtest together", () => {
    expect(q.gridcast.mae).toBe(250);
    expect(q.elia.mae).toBe(300);
    expect(q.gridcast.skill).toBeCloseTo(0.5);
    expect([q.backtestDays, q.liveDays]).toEqual([1, 2]);
    expect(q.byType.weekend).toMatchObject({ m: 300, days: 1 });
    expect(q.versions).toEqual(["v2"]);
  });

  it("says in the headline when the number is backtest only", () => {
    expect(headline(q, "28 d")).toBe("Mean error 250 MW over the last 28 days.");
    expect(headline(quality([days[0]]), "All")).toBe("Backtest error 200 MW over 1 day.");
    expect(headline(quality([]), "7 d")).toBe("No scored days in this period yet.");
    expect(periodNote(q, "2026-12-02")).toBe("Includes 1 backtest day from before 2 Dec, when the daily cycle started.");
  });
});

describe("windowTrack", () => {
  it("takes the live model first and the backtest for older days", () => {
    const row = (day: string, source: string, hit: boolean, regret_mw: number) => ({
      day,
      source,
      model_version: "v2",
      recommended_start: "",
      best_start: "",
      hit,
      regret_mw,
    });
    const metrics = {
      days: [row("2026-12-02", "backtest", false, 90), row("2026-12-02", "model", true, 0), row("2026-12-01", "backtest", true, 5), row("2026-12-01", "elia", true, 0)],
    } as unknown as WindowMetrics;
    expect(windowTrack(metrics)).toEqual([
      { day: "2026-12-01", hit: true, regret: 5, backtest: true },
      { day: "2026-12-02", hit: true, regret: 0, backtest: false },
    ]);
  });
});
