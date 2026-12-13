// Synthetic Elia Open Data answers for the browser tests: the pages read Elia from the
// browser, and the tests must not depend on the network. Shapes follow the queries in
// src/lib/elia.ts; values are smooth daily cycles in realistic ranges.
import type { Page, Route } from "@playwright/test";

const STEP = 900_000;
const BORDERS = ["France", "Netherlands", "Germany", "Luxembourg", "UnitedKingdom"];
const FUELS = ["Nuclear", "Natural Gas", "Wind Offshore", "Wind Onshore", "Solar", "Water", "Energy Storage", "Biofuels", "Other"];
const REGIONS = ["Antwerpen", "OostVlaanderen", "VlaamsBrabant", "Limburg", "WestVlaanderen", "Hainaut", "Liege", "Luxembourg", "Namur", "BrabantWallon", "Brussel", "Belgium"];

const hourOf = (t: number) => ((t / 3_600_000 + 1) % 24 + 24) % 24; // Brussels in winter
const dayOf = (t: number) => Math.floor((t + 3_600_000) / 86_400_000);
const sun = (t: number) => {
  const h = hourOf(t) - 8.5;
  return h <= 0 || h >= 8 ? 0 : Math.sin((h / 8) * Math.PI) ** 1.3;
};
const windAt = (t: number) => 1_800 + 1_200 * Math.sin(dayOf(t) * 1.7) + 400 * Math.cos((hourOf(t) / 24) * 2 * Math.PI);
const loadAt = (t: number) => 9_000 + 1_500 * Math.sin(((hourOf(t) - 9) / 24) * 2 * Math.PI) - (dayOf(t) % 7 >= 5 ? 900 : 0);
const iso = (t: number) => new Date(t).toISOString().replace(".000Z", "+00:00");

function range(where: string, now: number): [number, number] {
  const d = [...where.matchAll(/date'([^']+)'/g)].map((m) => Date.parse(m[1]));
  const from = d[0] ?? now - 86_400_000;
  // Measured data ends at "now"; forecasts run to the end of the range.
  return [from, d[1] ?? now + 2 * 86_400_000];
}

function steps(from: number, to: number, step = STEP): number[] {
  const out: number[] = [];
  for (let t = Math.ceil(from / step) * step; t < to; t += step) out.push(t);
  return out;
}

export function eliaRows(url: URL, now: number): unknown[] {
  const ds = url.pathname.split("/").at(-3) ?? "";
  const q = url.searchParams;
  const where = q.get("where") ?? "";
  const [from, to] = range(where, now);
  const past = (t: number) => t < now;
  switch (ds) {
    case "ods031":
    case "ods086": {
      if (q.get("group_by") === "datetime") {
        return steps(from, Math.min(to, now)).map((t) => ({ datetime: iso(t), m: windAt(t), da: windAt(t) * 1.1, wa: windAt(t) * 0.7, cap: 5_560, n: 5 }));
      }
      if (ds === "ods086") return [];
      return steps(from, to).flatMap((t) =>
        (["Offshore", "Onshore"] as const).map((o) => {
          const share = o === "Offshore" ? 0.45 : 0.55;
          return { datetime: iso(t), offshoreonshore: o, measured: past(t) ? windAt(t) * share : 0, forecast: windAt(t) * share * 1.05, n: past(t) ? 1 : 0, nf: 1 };
        }),
      );
    }
    case "ods209": {
      if (q.get("group_by") === "region") return REGIONS.map((r, i) => ({ region: r, capacity: r === "Belgium" ? 10_900 : 400 + i * 120 }));
      const cap = where.includes("'Belgium'") ? 10_900 : 1_200;
      return steps(from, to).map((t) => {
        const f = cap * 0.12 * sun(t);
        return { datetime: iso(t), measured: past(t) ? f * 0.95 : null, forecast: f, p10: f * 0.7, p90: f * 1.25, latest: f, ten: f, capacity: cap };
      });
    }
    case "ods001":
    case "ods002":
      return ds === "ods002" ? [] : steps(from, Math.min(to, now - 3_600_000)).map((t) => ({ datetime: iso(t), mw: loadAt(t) }));
    case "ods192":
      return steps(from, Math.min(to, now - 30 * 3_600_000), 3_600_000).map((t) => {
        const c = 60 + ((loadAt(t) - windAt(t) - 10_900 * 0.12 * sun(t)) / 9_500) * 230;
        return { datetime: iso(t), consumption: c, production: c * 0.95 };
      });
    case "ods201":
      return steps(from, Math.min(to, now - 8 * 3_600_000)).flatMap((t) =>
        FUELS.map((f) => ({
          datetime: iso(t),
          fuel: f,
          mw: { Nuclear: 2_050, "Natural Gas": 1_800, "Wind Offshore": windAt(t) * 0.45, "Wind Onshore": windAt(t) * 0.55, Solar: 10_900 * 0.12 * sun(t), Water: 120, "Energy Storage": 80, Biofuels: 300, Other: 420 }[f],
        })),
      );
    case "ods026":
    case "ods160":
      return ds === "ods026"
        ? []
        : steps(from, Math.min(to, now - 1_800_000)).flatMap((t) =>
            BORDERS.map((b, i) => ({ datetime: iso(t), controlarea: b, mw: [-1_200, 600, -300, 90, 700][i] + 200 * Math.sin(hourOf(t) / 3 + i) })),
          );
    default:
      return [];
  }
}

/** Answer every Elia request from the synthetic data, or fail them all to test the fallbacks. */
export async function mockElia(page: Page, now: Date, mode: "ok" | "down" = "ok") {
  await page.route("https://opendata.elia.be/**", (route: Route) =>
    mode === "down"
      ? route.fulfill({ status: 503, body: "", headers: { "access-control-allow-origin": "*" } })
      : route.fulfill({ json: eliaRows(new URL(route.request().url()), now.getTime()), headers: { "access-control-allow-origin": "*" } }),
  );
}

/** Day-ahead prices for 8 and 9 Dec. The sample snapshot only holds them once the export writes
 * prices, so the tests add them to the snapshot index and serve them here. */
export async function mockPrices(page: Page) {
  const files: Record<string, string> = { "/v1/prices/today": "prices/today.json", "/v1/prices/tomorrow": "prices/tomorrow.json" };
  await page.route("**/data/index.json", async (route: Route) => {
    const res = await route.fetch();
    route.fulfill({ response: res, json: { ...(await res.json()), ...files } });
  });
  const day = (d: string, start: number) => {
    const timestamps = Array.from({ length: 96 }, (_, i) => new Date(start + i * STEP).toISOString().replace(".000Z", "Z"));
    const price = timestamps.map((_, i) => {
      const h = i / 4;
      return Math.round((95 + 45 * Math.sin(((h - 3) / 24) * 4 * Math.PI) - 30 * Math.exp(-((h - 13) ** 2) / 4)) * 100) / 100;
    });
    return { day: d, zone: "BE", unit: "EUR/MWh", source: "Energy-Charts, Bundesnetzagentur | SMARD.de", fetched_at: "2026-12-08T07:30:00Z", timestamps, price };
  };
  await page.route("**/data/prices/today.json", (r: Route) => r.fulfill({ json: day("2026-12-08", Date.parse("2026-12-07T23:00:00Z")) }));
  await page.route("**/data/prices/tomorrow.json", (r: Route) => r.fulfill({ json: day("2026-12-09", Date.parse("2026-12-08T23:00:00Z")) }));
}
