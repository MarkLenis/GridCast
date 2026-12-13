// Tomorrow's signal for the home page: our load forecast from the snapshot or API, Elia's wind
// and solar forecasts for tomorrow, and the thresholds from the last 28 days of measured residual
// load. Measured load comes from our own history; only wind and solar are read from Elia.
import { useEffect, useState } from "react";
import { type History, get, paths } from "./data";
import { type Steps, addDays, key, solar, wind } from "./elia";
import { type DaySignal, type Thresholds, combine, hourly, rate, thresholds } from "./signal";
import { type Site, loadSite } from "./site";

export interface TomorrowData {
  site: Site;
  day: string | null; // the forecast's target day
  signal: DaySignal | null; // null: no load forecast for tomorrow
  thresholds: Thresholds | null;
  eliaError: boolean;
}

const steps = (pairs: [string, number | null][]): Steps => new Map(pairs.map(([t, v]) => [key(t), v]));

function historySeries(h: History, name: string): Steps {
  const s = h.series.find((x) => x.key === name);
  return steps(s ? h.timestamps.map((t, i) => [t, s.p50[i]]) : []);
}

// A rated day does not change once Elia's 11:00 forecasts are out, so the browser keeps the last one
// and shows it at once on the next visit: reading a month of wind from Elia can take several seconds.
const CACHE = "gridcast:signal";
interface Cached {
  id: string;
  signal: DaySignal;
  thresholds: Thresholds | null;
}

function cached(id: string): Cached | null {
  try {
    const c = JSON.parse(localStorage.getItem(CACHE) ?? "null") as Cached | null;
    return c && c.id === id && c.signal?.renewables ? c : null;
  } catch {
    return null;
  }
}

function remember(c: Cached) {
  try {
    localStorage.setItem(CACHE, JSON.stringify(c));
  } catch {
    // Private mode or a full quota: the next visit loads from Elia again.
  }
}

let promise: Promise<TomorrowData> | null = null;

export function loadTomorrow(): Promise<TomorrowData> {
  promise ??= (async () => {
    const site = await loadSite();
    const forecast = site.forecast;
    const day = forecast?.target_day ?? null;
    const id = forecast && day ? `${day}|${forecast.source}|${forecast.issued_at}` : "";
    const hit = id ? cached(id) : null;
    if (hit) return { site, day, signal: hit.signal, thresholds: hit.thresholds, eliaError: false };

    const today = day ? addDays(day, -1) : new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date());
    const from = addDays(today, -29);
    const to = addDays(today, 2);
    const [history, w, s] = await Promise.all([
      get<History>(paths.history(30, "hour")).catch(() => null),
      wind(from, to).catch(() => null),
      solar(from, to).catch(() => null),
    ]);
    const eliaError = !w || !s;
    const load = history ? hourly(historySeries(history, "measured")) : new Map();
    const measuredResidual =
      w && s ? combine([load, hourly(w.offshore.measured), hourly(w.onshore.measured), hourly(s.measured)], [1, -1, -1, -1]) : new Map();
    const t = day ? thresholds(measuredResidual, day) : null;
    const signal =
      forecast && day
        ? rate(
            day,
            hourly(steps(forecast.intervals.map((r) => [r.interval_start, r.p50]))).get(day) ?? Array(24).fill(null),
            w ? hourly(w.offshore.forecast).get(day) : undefined,
            w ? hourly(w.onshore.forecast).get(day) : undefined,
            s ? hourly(s.forecast).get(day) : undefined,
            t,
          )
        : null;
    if (id && signal?.renewables && !eliaError) remember({ id, signal, thresholds: t });
    return { site, day, signal, thresholds: t, eliaError };
  })();
  return promise;
}

export function useTomorrow(): TomorrowData | null {
  const [data, setData] = useState<TomorrowData | null>(null);
  useEffect(() => {
    let live = true;
    loadTomorrow().then((d) => live && setData(d));
    return () => {
      live = false;
    };
  }, []);
  return data;
}

/** Load a promise once in a component; `null` while loading, an Error when it failed. */
export function useAsync<T>(make: () => Promise<T>, deps: unknown[]): T | null | Error {
  const [value, setValue] = useState<T | null | Error>(null);
  useEffect(() => {
    let live = true;
    setValue(null);
    make().then(
      (v) => live && setValue(v),
      (e: unknown) => live && setValue(e instanceof Error ? e : new Error(String(e))),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return value;
}
