import { describe, expect, it } from "vitest";
import { dayOption, yRange } from "../src/lib/charts";
import type { Forecast } from "../src/lib/data";
import { runGrid } from "../src/lib/runs";
import { decisionRow, windowClock, windowRange } from "../src/lib/text";
import type { Decision, WorkflowRun } from "../src/lib/data";

function forecast(n: number, degraded = false): Forecast {
  const start = Date.parse("2026-12-08T23:00:00Z");
  return {
    target_day: "2026-12-09",
    source: degraded ? "elia" : "model",
    model_version: degraded ? "day_ahead" : "v2",
    method: "stored",
    degraded,
    issued_at: "2026-12-08T08:00:00Z",
    intervals: Array.from({ length: n }, (_, i) => {
      const p50 = 8_000 + 2_000 * Math.sin((i / n) * Math.PI);
      return { interval_start: new Date(start + i * 900_000).toISOString(), p10: p50 - 300, p50, p90: p50 + 300 };
    }),
  };
}

describe("charts", () => {
  it("keeps three round steps on the y axis", () => {
    const [low, high] = yRange([3_400, 12_700]);
    expect(low % 1_000).toBe(0);
    expect((high - low) % 3_000).toBe(0);
    expect(high).toBeGreaterThanOrEqual(12_700);
    expect(yRange([])).toEqual([6_000, 12_000]);
  });

  it("draws the band, the P50 and the windows of tomorrow", () => {
    const f = forecast(96);
    const best = { start: f.intervals[0].interval_start, end: f.intervals[12].interval_start, mean_p50_mw: 8_000 };
    const option = dayOption({ forecast: f, best }) as { series: { name: string; markArea?: { data: unknown[] } }[]; xAxis: { data: string[] } };
    expect(option.series.map((s) => s.name)).toEqual(["p10", "band", "P50"]);
    expect(option.series[2].markArea?.data).toHaveLength(1);
    expect(option.xAxis.data[0]).toBe("00:00");
  });

  it("handles clock-change days of 92 and 100 intervals", () => {
    for (const n of [92, 100]) {
      const option = dayOption({ forecast: forecast(n) }) as { xAxis: { data: string[] } };
      expect(option.xAxis.data).toHaveLength(n);
    }
  });
});

describe("wording", () => {
  it("writes a window that ends at midnight as 24:00", () => {
    expect(windowClock("2026-12-09T23:00:00Z", "2026-12-09")).toBe("24:00");
    expect(windowRange({ start: "2026-12-09T20:00:00Z", end: "2026-12-09T23:00:00Z" }, "2026-12-09")).toBe("21:00–24:00");
  });

  it("turns a gate verdict into a table row", () => {
    const d: Decision = {
      decided_at: "2026-12-06T11:30:00Z",
      kind: "gate_rejected",
      model_version: null,
      features: "v2",
      summary: "calibrated_interval: P10-P90 coverage 0.680, allowed 0.70..0.90",
      detail: {},
      run_url: null,
    };
    expect(decisionRow(d)).toMatchObject({
      date: "6 Dec",
      decision: "Rejected at gate",
      model: "v2",
      numbers: "P10–P90 coverage 0.680, allowed 0.70–0.90",
      reason: "Coverage outside the gate range",
    });
  });

  it("lays runs out per workflow and day, a failure winning the day", () => {
    const run = (workflow: string, started_at: string, status = "ok"): WorkflowRun => ({
      workflow,
      trigger: "schedule",
      status,
      started_at,
      finished_at: started_at,
      run_url: null,
      steps: [],
    });
    const grid = runGrid([run("daily", "2026-12-07T06:15:00Z", "failed"), run("daily", "2026-12-07T08:00:00Z"), run("site", "2026-12-08T07:00:00Z")], "2026-12-08", 3);
    expect(grid.map((r) => r.workflow)).toEqual(["daily", "train", "watchdog", "site"]);
    expect(grid[0].cells.map((c) => c.status)).toEqual([null, "fail", null]);
    expect(grid[3].cells[2].status).toBe("ok");
  });
});
