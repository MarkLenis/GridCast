// Elia Open Data, read straight from the browser (the Explore API allows any origin).
// Wind, solar, generation by fuel, border flows and CO2 intensity: series GridCast does not
// store. Everything here is CC BY 4.0, Elia; every page that shows it says so.
import { TZ } from "./time";

export const ELIA = "https://opendata.elia.be/api/explore/v2.1/catalog/datasets";
export const ELIA_PORTAL = "https://opendata.elia.be";

const TIMEOUT_MS = 20_000;
const cache = new Map<string, Promise<unknown[]>>();

type Params = Record<string, string>;

/** The export URL of a dataset query, in `json` or `csv`. */
export function exportUrl(dataset: string, params: Params, format: "json" | "csv" = "json"): string {
  const q = new URLSearchParams(params);
  if (format === "csv") q.set("delimiter", ",");
  return `${ELIA}/${dataset}/exports/${format}?${q}`;
}

async function fetchRows(url: string): Promise<unknown[]> {
  // One retry: the API now and then drops a long export.
  for (let attempt = 0; ; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    try {
      const response = await fetch(url, { signal: controller.signal, headers: { accept: "application/json" } });
      if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
      return (await response.json()) as unknown[];
    } catch (e) {
      if (attempt >= 1) throw e;
    } finally {
      clearTimeout(timer);
    }
  }
}

/** Rows of a dataset export (no 100-row limit), cached per page. */
export function rows<T>(dataset: string, params: Params): Promise<T[]> {
  const url = exportUrl(dataset, params);
  if (!cache.has(url)) cache.set(url, fetchRows(url));
  return cache.get(url) as Promise<T[]>;
}

export function resetElia() {
  cache.clear();
}

// --- time ------------------------------------------------------------------------

const localFmt = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23" });

/** Brussels day "YYYY-MM-DD" and hour of an instant. */
export function brussels(t: Date | string): { day: string; hour: number } {
  const p = Object.fromEntries(localFmt.formatToParts(new Date(t)).map((x) => [x.type, x.value]));
  return { day: `${p.year}-${p.month}-${p.day}`, hour: Number(p.hour) };
}

/** UTC instant of local midnight starting a Brussels day "YYYY-MM-DD" (UTC+1 or UTC+2). */
export function midnight(day: string): Date {
  const base = Date.parse(`${day}T00:00:00Z`);
  for (const hours of [1, 2]) {
    const t = new Date(base - hours * 3_600_000);
    const b = brussels(t);
    if (b.day === day && b.hour === 0) return t;
  }
  return new Date(base - 3_600_000);
}

/** "YYYY-MM-DD" of the Brussels day a number of days from today. */
export function localDay(offsetDays = 0, now = new Date()): string {
  const d = new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(now);
  const t = new Date(`${d}T12:00:00Z`);
  t.setUTCDate(t.getUTCDate() + offsetDays);
  return t.toISOString().slice(0, 10);
}

export const addDays = (day: string, n: number) => {
  const t = new Date(`${day}T12:00:00Z`);
  t.setUTCDate(t.getUTCDate() + n);
  return t.toISOString().slice(0, 10);
};

const iso = (d: Date) => d.toISOString().replace(".000Z", "Z");
/** ODSQL condition for the Brussels days [from, to). */
export const between = (from: string, to: string) =>
  `datetime>=date'${iso(midnight(from))}' and datetime<date'${iso(midnight(to))}'`;

/** A series of 15-minute values keyed by UTC start, ISO "…Z". */
export type Steps = Map<string, number | null>;
export const key = (t: string) => new Date(t).toISOString();

// --- wind ------------------------------------------------------------------------

export interface WindRow {
  datetime: string;
  offshoreonshore: "Offshore" | "Onshore";
  measured: number | null;
  forecast: number | null; // day-ahead, as published at 11:00 the day before
  n: number; // rows with a measured value
  nf: number; // rows with a forecast
}
export interface Wind {
  offshore: { measured: Steps; forecast: Steps };
  onshore: { measured: Steps; forecast: Steps };
}

/** Offshore and onshore wind, measured and day-ahead (11:00) forecast, for Brussels days [from, to).
 * The historical set (ods031) runs two days behind; the near-real-time one (ods086) covers the rest. */
export async function wind(from: string, to: string): Promise<Wind> {
  const where = between(from, to);
  const group = { group_by: "datetime,offshoreonshore", where };
  const [hist, recent] = await Promise.all([
    rows<WindRow>("ods031", { ...group, select: "datetime,offshoreonshore,sum(measured) as measured,sum(dayahead11hforecast) as forecast,count(measured) as n,count(dayahead11hforecast) as nf" }).catch(() => []),
    rows<WindRow>("ods086", { ...group, select: "datetime,offshoreonshore,sum(realtime) as measured,sum(dayahead11hforecast) as forecast,count(realtime) as n,count(dayahead11hforecast) as nf" }).catch(() => []),
  ]);
  if (!hist.length && !recent.length) throw new Error("no wind data from Elia");
  const out: Wind = { offshore: { measured: new Map(), forecast: new Map() }, onshore: { measured: new Map(), forecast: new Map() } };
  // Recent first, history over it: validated values win where both exist.
  for (const r of [...recent, ...hist]) {
    const s = r.offshoreonshore === "Offshore" ? out.offshore : out.onshore;
    const k = key(r.datetime);
    if (r.n) s.measured.set(k, r.measured);
    if (r.nf) s.forecast.set(k, r.forecast);
  }
  return out;
}

export interface Scored {
  t: string;
  measured: number;
  dayAhead: number | null;
  weekAhead: number | null;
}

/** Wind (all of Belgium) measured against Elia's day-ahead and week-ahead forecasts, and the
 * monitored capacity, from the validated history (ods031). */
export async function windScores(from: string, to: string): Promise<{ steps: Scored[]; capacity: number | null }> {
  const r = await rows<{ datetime: string; m: number | null; da: number | null; wa: number | null; cap: number | null; n: number }>("ods031", {
    select: "datetime,sum(measured) as m,sum(dayahead11hforecast) as da,sum(weekaheadforecast) as wa,sum(monitoredcapacity) as cap,count(measured) as n",
    group_by: "datetime",
    where: between(from, to),
  });
  const steps = r.filter((x) => x.n && x.m != null).map((x) => ({ t: key(x.datetime), measured: x.m!, dayAhead: x.da, weekAhead: x.wa }));
  const cap = r.length ? r[r.length - 1].cap : null;
  return { steps: steps.sort((a, b) => a.t.localeCompare(b.t)), capacity: cap };
}

/** Solar (all of Belgium) measured against Elia's day-ahead forecast (ods209). */
export async function solarScores(from: string, to: string): Promise<{ steps: Scored[]; capacity: number | null }> {
  const s = await solar(from, to);
  const steps: Scored[] = [];
  for (const [t, m] of s.measured) if (m != null) steps.push({ t, measured: m, dayAhead: s.forecast.get(t) ?? null, weekAhead: null });
  return { steps: steps.sort((a, b) => a.t.localeCompare(b.t)), capacity: s.capacity };
}

// --- solar -----------------------------------------------------------------------

export const PROVINCES = [
  ["Antwerpen", "Antwerp"],
  ["OostVlaanderen", "East Flanders"],
  ["VlaamsBrabant", "Flemish Brabant"],
  ["Limburg", "Limburg"],
  ["WestVlaanderen", "West Flanders"],
  ["Hainaut", "Hainaut"],
  ["Liege", "Liège"],
  ["Luxembourg", "Luxembourg"],
  ["Namur", "Namur"],
  ["BrabantWallon", "Walloon Brabant"],
  ["Brussel", "Brussels"],
] as const;
export type Region = (typeof PROVINCES)[number][0] | "Belgium";

export interface SolarRow {
  datetime: string;
  measured: number | null;
  forecast: number | null; // day-ahead (11:00)
  p10: number | null;
  p90: number | null;
  latest: number | null; // most recent forecast
  ten: number | null; // day+10 forecast, further out
  capacity: number | null;
}
export interface Solar {
  measured: Steps;
  forecast: Steps; // day-ahead where published, else the most recent, else day+10
  p10: Steps;
  p90: Steps;
  capacity: number | null; // MW monitored
}

/** Solar for a region (all grid connections), Brussels days [from, to), from ods209. */
export async function solar(from: string, to: string, region: Region = "Belgium"): Promise<Solar> {
  const r = await rows<SolarRow>("ods209", {
    select: "datetime,measured_upscaled as measured,dayahead11hforecast as forecast,dayahead11hconfidence10 as p10,dayahead11hconfidence90 as p90,mostrecentforecast as latest,dayplustenforecast as ten,monitoredcapacity as capacity",
    where: `${between(from, to)} and region='${region}' and gridconnectiontype='Total'`,
    order_by: "datetime",
  });
  if (!r.length) throw new Error("no solar data from Elia");
  const out: Solar = { measured: new Map(), forecast: new Map(), p10: new Map(), p90: new Map(), capacity: null };
  for (const x of r) {
    const k = key(x.datetime);
    if (x.measured != null) out.measured.set(k, x.measured);
    const f = x.forecast ?? x.latest ?? x.ten;
    if (f != null) out.forecast.set(k, f);
    if (x.p10 != null) out.p10.set(k, x.p10);
    if (x.p90 != null) out.p90.set(k, x.p90);
    if (x.capacity != null) out.capacity = x.capacity;
  }
  return out;
}

/** Monitored solar capacity per province on a day, MW (ods209). */
export async function solarCapacity(day: string): Promise<Partial<Record<Region, number>>> {
  const r = await rows<{ region: Region; capacity: number | null }>("ods209", {
    select: "region,max(monitoredcapacity) as capacity",
    group_by: "region",
    where: `${between(day, addDays(day, 1))} and gridconnectiontype='Total'`,
  });
  return Object.fromEntries(r.filter((x) => x.capacity != null).map((x) => [x.region, x.capacity!]));
}

// --- generation by fuel ----------------------------------------------------------

export const FUELS = [
  { key: "nuclear", label: "Nuclear" },
  { key: "gas", label: "Gas" },
  { key: "offshore", label: "Offshore wind" },
  { key: "onshore", label: "Onshore wind" },
  { key: "solar", label: "Solar" },
  { key: "hydro", label: "Hydro and storage" },
  { key: "other", label: "Other" },
  { key: "imports", label: "Imports" },
] as const;
export type Fuel = (typeof FUELS)[number]["key"];

const FUEL_OF: Record<string, Fuel> = {
  Nuclear: "nuclear",
  "Natural Gas": "gas",
  "Wind Offshore": "offshore",
  "Wind Onshore": "onshore",
  Solar: "solar",
  Water: "hydro",
  "Energy Storage": "hydro",
};

export interface MixStep {
  t: string;
  mw: Record<Fuel, number>;
}

/** Generation by fuel, Elia's eight categories folded into the site's, from ods201.
 * Imports is net import from the border flows, where known. */
export async function generation(from: string, to: string): Promise<MixStep[]> {
  const r = await rows<{ datetime: string; fuel: string; mw: number | null }>("ods201", {
    select: "datetime,fueltypepublication as fuel,sum(generatedpower) as mw",
    group_by: "datetime,fueltypepublication",
    where: between(from, to),
  });
  const by = new Map<string, Record<Fuel, number>>();
  for (const x of r) {
    const k = key(x.datetime);
    const m = by.get(k) ?? { nuclear: 0, gas: 0, offshore: 0, onshore: 0, solar: 0, hydro: 0, other: 0, imports: 0 };
    m[FUEL_OF[x.fuel] ?? "other"] += Math.max(0, x.mw ?? 0);
    by.set(k, m);
  }
  return [...by.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([t, mw]) => ({ t, mw }));
}

// --- borders ---------------------------------------------------------------------

export const BORDERS = [
  { key: "France", label: "France", short: "FR" },
  { key: "Netherlands", label: "Netherlands", short: "NL" },
  { key: "Germany", label: "Germany", short: "DE" },
  { key: "Luxembourg", label: "Luxembourg", short: "LU" },
  { key: "United Kingdom", label: "Great Britain", short: "GB" },
] as const;
export type Border = (typeof BORDERS)[number]["key"];

export interface FlowStep {
  t: string;
  /** Import into Belgium per border, MW: Elia publishes export as positive, so the sign is flipped. */
  import: Partial<Record<Border, number>>;
}

/** Physical flows by border, near real time (ods160, today) with history (ods026) before it. */
export async function flows(from: string, to: string): Promise<FlowStep[]> {
  const where = between(from, to);
  const select = "datetime,controlarea,physicalflowatborder as mw";
  const [hist, recent] = await Promise.all([
    rows<{ datetime: string; controlarea: string; mw: number | null }>("ods026", { select, where }).catch(() => []),
    rows<{ datetime: string; controlarea: string; mw: number | null }>("ods160", { select, where }).catch(() => []),
  ]);
  if (!hist.length && !recent.length) throw new Error("no flow data from Elia");
  const by = new Map<string, Partial<Record<Border, number>>>();
  for (const x of [...hist, ...recent]) {
    if (x.mw == null) continue;
    const k = key(x.datetime);
    const area = (x.controlarea === "UnitedKingdom" ? "United Kingdom" : x.controlarea) as Border;
    const m = by.get(k) ?? {};
    m[area] = -x.mw;
    by.set(k, m);
  }
  return [...by.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([t, imp]) => ({ t, import: imp }));
}

export const netImport = (s: FlowStep) => Object.values(s.import).reduce((a, b) => a + (b ?? 0), 0);

// --- load and CO2 ----------------------------------------------------------------

/** Measured total load, near real time (ods002, today) and history (ods001). */
export async function load(from: string, to: string): Promise<Steps> {
  const where = `${between(from, to)}`;
  const [hist, recent] = await Promise.all([
    rows<{ datetime: string; mw: number | null }>("ods001", { select: "datetime,totalload as mw", where: `${where} and totalload is not null` }).catch(() => []),
    rows<{ datetime: string; mw: number | null }>("ods002", { select: "datetime,measured as mw", where: `${where} and measured is not null` }).catch(() => []),
  ]);
  if (!hist.length && !recent.length) throw new Error("no load data from Elia");
  const out: Steps = new Map();
  for (const x of [...recent, ...hist]) out.set(key(x.datetime), x.mw);
  return out;
}

export interface Co2Hour {
  t: string;
  consumption: number | null; // g CO2/kWh, consumption-based
  production: number | null;
}

/** Hourly CO2 intensity of consumption and production, published the next day (ods192). */
export async function co2(from: string, to: string): Promise<Co2Hour[]> {
  const r = await rows<{ datetime: string; consumption: number | null; production: number | null }>("ods192", {
    select: "datetime,consumption,production",
    where: between(from, to),
    order_by: "datetime",
  });
  return r.map((x) => ({ t: key(x.datetime), consumption: x.consumption, production: x.production }));
}

/** The newest step in a series, or null. */
export function latest<T extends { t: string }>(steps: T[]): T | null {
  return steps.length ? steps[steps.length - 1] : null;
}
