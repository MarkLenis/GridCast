import { describe, expect, it } from "vitest";
import { addDays, between, brussels, midnight } from "../src/lib/elia";
import { bestBlock, capture, hourly, levelOf, rate, runs, seasonalStart, thresholds, verdict, verdictNote } from "../src/lib/signal";
import { cheapest, contract } from "../src/islands/Prices";
import { bestSpan } from "../src/islands/Solar";

describe("Brussels days", () => {
  it("finds local midnight in winter and summer", () => {
    expect(midnight("2026-12-09").toISOString()).toBe("2026-12-08T23:00:00.000Z");
    expect(midnight("2026-07-01").toISOString()).toBe("2026-06-30T22:00:00.000Z");
  });

  it("handles the clock change days", () => {
    expect(midnight("2026-03-29").toISOString()).toBe("2026-03-28T23:00:00.000Z");
    expect(midnight("2026-10-25").toISOString()).toBe("2026-10-24T22:00:00.000Z");
  });

  it("maps an instant to the Brussels day and hour", () => {
    expect(brussels("2026-12-08T23:30:00Z")).toEqual({ day: "2026-12-09", hour: 0 });
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
  });

  it("writes an ODSQL range over local days", () => {
    expect(between("2026-12-08", "2026-12-10")).toBe("datetime>=date'2026-12-07T23:00:00Z' and datetime<date'2026-12-09T23:00:00Z'");
  });
});

describe("signal", () => {
  const flat = (v: number) => Array.from({ length: 24 }, () => v);

  it("averages quarter hours per local hour", () => {
    const steps = new Map<string, number | null>([
      ["2026-12-08T23:00:00.000Z", 100],
      ["2026-12-08T23:15:00.000Z", 200],
      ["2026-12-08T23:30:00.000Z", null],
    ]);
    expect(hourly(steps).get("2026-12-09")?.[0]).toBe(150);
  });

  it("splits hours into thirds of the last 28 days", () => {
    const residual = new Map<string, (number | null)[]>();
    for (let i = 1; i <= 30; i++) residual.set(addDays("2026-12-09", -i), Array.from({ length: 24 }, (_, h) => h * 100));
    const t = thresholds(residual, "2026-12-09")!;
    expect(t.days).toBe(28);
    expect(t.q[0]).toBeCloseTo(766.67, 1);
    expect(t.q[1]).toBeCloseTo(1533.33, 1);
    expect(t.typical).toBe(8);
    expect(levelOf(500, t.q)).toBe("g");
    expect(levelOf(1000, t.q)).toBe("a");
    expect(levelOf(2000, t.q)).toBe("r");
  });

  it("needs a week of history for thresholds", () => {
    const residual = new Map([["2026-12-08", flat(1)]]);
    expect(thresholds(residual, "2026-12-09")).toBeNull();
  });

  it("rates hours on load minus wind and solar", () => {
    const t = { q: [3000, 6000] as [number, number], typical: 8, days: 28 };
    const load = flat(8000);
    const off = Array.from({ length: 24 }, (_, h) => (h < 6 ? 4000 : 500));
    const s = rate("2026-12-09", load, off, flat(1000), flat(0), t);
    expect(s.renewables).toBe(true);
    expect(s.hours[0].residual).toBe(3000);
    expect(s.hours[0].level).toBe("a");
    expect(s.hours[12].level).toBe("r");
    expect(s.counts).toEqual({ g: 0, a: 6, r: 18 });
    expect(runs(s, "a")).toBe("00:00–06:00");
    expect(verdict(s, false)).toBe("Tomorrow: no green hours");
    expect(verdictNote(s, t)).toContain("typical day in the last four weeks had 8");
  });

  it("falls back to load only without wind and solar", () => {
    const s = rate("2026-12-09", flat(8000), undefined, undefined, undefined, null);
    expect(s.renewables).toBe(false);
    expect(s.hours.every((h) => h.level == null)).toBe(true);
    expect(verdict(s, false)).toBe("No signal for tomorrow yet");
  });

  it("finds the best block and skips gaps", () => {
    expect(bestBlock([5, 1, 1, 9, 0, null, 0], 2)).toBe(1);
    expect(bestBlock([null, null], 2)).toBeNull();
  });

  it("scores a window against the best possible one", () => {
    const co2 = Array.from({ length: 24 }, (_, h) => (h < 3 ? 100 : 200));
    expect(capture(co2, 0, 3)).toBe(1);
    expect(capture(co2, 10, 3)).toBeLessThan(0);
    expect(capture(co2, null, 3)).toBeNull();
  });

  it("uses midday in summer and night in winter", () => {
    expect(seasonalStart("2026-07-01", 3)).toBe(12);
    expect(seasonalStart("2026-12-01", 3)).toBe(1);
  });
});

describe("prices", () => {
  it("finds the cheapest block", () => {
    expect(cheapest([50, 10, 20, -5, 80], 2)).toEqual({ start: 2, mean: 7.5 });
    expect(cheapest([null, 1], 2)).toBeNull();
  });

  it("converts an exchange price to a contract price", () => {
    // 100 €/MWh = 10 c€/kWh, × 1.05 + 1.2, plus 6 % VAT
    expect(contract(100, 1.05, 1.2)).toBeCloseTo(12.402, 6);
  });
});

describe("solar", () => {
  it("marks the span at half the peak or more", () => {
    const curve = [0, 2, 6, 10, 6, 2, 0].map((p50, i) => ({ t: String(i), p50, p10: null, p90: null }));
    expect(bestSpan(curve)).toEqual({ start: 2, end: 5, share: 22 / 26 });
    expect(bestSpan(curve.map((c) => ({ ...c, p50: 0 })))).toBeNull();
  });
});
