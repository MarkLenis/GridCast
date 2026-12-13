// Everything the Tomorrow pages need, loaded once per page: our load forecast and history from
// the snapshot or API, wind, solar, load and CO2 from Elia in the browser.
import { useEffect, useState } from "react";
import { type History, get, paths } from "./data";
import { type Solar, type Steps, type Wind, addDays, co2, key, load, solar, wind } from "./elia";
import { type DaySignal, type Thresholds, combine, hourly, rate, thresholds } from "./signal";
import { type Site, loadSite } from "./site";

export interface TomorrowData {
  site: Site;
  day: string | null; // the forecast's target day
  signal: DaySignal | null; // null: no load forecast for tomorrow
  thresholds: Thresholds | null;
  /** Per past day: residual from forecasts (ours, Elia's wind and solar) and from measurements. */
  forecastResidual: Map<string, (number | null)[]>;
  measuredResidual: Map<string, (number | null)[]>;
  co2: Map<string, (number | null)[]>;
  levelsOf: (day: string) => DaySignal | null; // a past day rated from its own forecasts
  eliaError: boolean;
  wind: Wind | null;
  solar: Solar | null;
}

const steps = (pairs: [string, number | null][]): Steps => new Map(pairs.map(([t, v]) => [key(t), v]));

function historySeries(h: History, name: string): Steps {
  const s = h.series.find((x) => x.key === name);
  return steps(s ? h.timestamps.map((t, i) => [t, s.p50[i]]) : []);
}

let promise: Promise<TomorrowData> | null = null;

export function loadTomorrow(): Promise<TomorrowData> {
  promise ??= (async () => {
    const site = await loadSite();
    const forecast = site.forecast;
    const day = forecast?.target_day ?? null;
    const today = day ? addDays(day, -1) : new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date());
    const from = addDays(today, -31);
    const to = addDays(today, 2);
    const [history, w, s, l, c] = await Promise.all([
      get<History>(paths.history(30, "hour")).catch(() => null),
      wind(from, to).catch(() => null),
      solar(from, to).catch(() => null),
      load(from, today).catch(() => null),
      co2(from, today).catch(() => null),
    ]);
    const eliaError = !w || !s;
    const H = {
      offF: w ? hourly(w.offshore.forecast) : new Map(),
      onF: w ? hourly(w.onshore.forecast) : new Map(),
      offM: w ? hourly(w.offshore.measured) : new Map(),
      onM: w ? hourly(w.onshore.measured) : new Map(),
      solF: s ? hourly(s.forecast) : new Map(),
      solM: s ? hourly(s.measured) : new Map(),
      load: l ? hourly(l) : history ? hourly(historySeries(history, "measured")) : new Map(),
      ours: history ? hourly(historySeries(history, "gridcast")) : new Map(),
    };
    const measuredResidual = w && s ? combine([H.load, H.offM, H.onM, H.solM], [1, -1, -1, -1]) : new Map();
    const forecastResidual = w && s ? combine([H.ours, H.offF, H.onF, H.solF], [1, -1, -1, -1]) : new Map();
    const co2h = new Map<string, (number | null)[]>();
    if (c) for (const [d, v] of hourly(steps(c.map((x) => [x.t, x.consumption])))) co2h.set(d, v);

    const t = day ? thresholds(measuredResidual, day) : null;
    const signal = forecast && day ? rate(day, hourly(steps(forecast.intervals.map((r) => [r.interval_start, r.p50]))).get(day) ?? Array(24).fill(null), H.offF.get(day), H.onF.get(day), H.solF.get(day), t) : null;
    const levelsOf = (d: string) => {
      const ours = H.ours.get(d);
      const td = thresholds(measuredResidual, d);
      return ours ? rate(d, ours, H.offF.get(d), H.onF.get(d), H.solF.get(d), td) : null;
    };
    return { site, day, signal, thresholds: t, forecastResidual, measuredResidual, co2: co2h, levelsOf, eliaError, wind: w, solar: s };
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
