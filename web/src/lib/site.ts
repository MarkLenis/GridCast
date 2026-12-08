// Site-wide state every island shows the same way: mode badge, degraded labels, footer.
import { useEffect, useState } from "react";
import { type Forecast, type Meta, type Mode, get, mode, paths, snapshotMeta } from "./data";
import { daysBetween, longDate, stamp } from "./time";

export const STALE_AFTER_HOURS = 30;

export interface Site {
  mode: Mode;
  meta: Meta | null;
  forecast: Forecast | null;
  degraded: boolean;
  version: string | null; // our model version behind tomorrow's forecast
  stale: boolean;
  staleDays: number;
}

let sitePromise: Promise<Site> | null = null;

export function loadSite(): Promise<Site> {
  sitePromise ??= (async () => {
    const [m, meta] = await Promise.all([mode(), snapshotMeta()]);
    const forecast = await get<Forecast>(paths.tomorrow).catch(() => null);
    const degraded = forecast ? forecast.degraded : true;
    const ageHours = meta ? (Date.now() - new Date(meta.exported_at).getTime()) / 3_600_000 : 0;
    const stale = m === "snapshot" && !!meta && ageHours > STALE_AFTER_HOURS;
    return {
      mode: m,
      meta,
      forecast,
      degraded,
      version: forecast && forecast.source === "model" ? forecast.model_version : null,
      stale,
      staleDays: meta ? Math.max(1, daysBetween(meta.generated_for, new Date().toISOString().slice(0, 10))) : 0,
    };
  })();
  return sitePromise;
}

export function useSite(): Site | null {
  const [site, setSite] = useState<Site | null>(null);
  useEffect(() => {
    let live = true;
    loadSite().then((s) => live && setSite(s));
    return () => {
      live = false;
    };
  }, []);
  return site;
}

/** Load an API path once; `null` while loading, an Error when it is not available. */
export function useData<T>(path: string | null): T | null | Error {
  const [value, setValue] = useState<T | null | Error>(null);
  useEffect(() => {
    if (!path) return;
    let live = true;
    setValue(null);
    get<T>(path).then(
      (v) => live && setValue(v),
      (e: unknown) => live && setValue(e instanceof Error ? e : new Error(String(e))),
    );
    return () => {
      live = false;
    };
  }, [path]);
  return value;
}

export const ready = <T,>(v: T | null | Error): v is T => v != null && !(v instanceof Error);

export function modeLabel(site: Site): { text: string; kind: "live" | "snapshot" | "stale" | "degraded" } {
  if (site.degraded && site.forecast) return { text: "Degraded", kind: "degraded" };
  if (site.mode === "live") return { text: "Live", kind: "live" };
  const at = site.meta ? stamp(site.meta.exported_at) : "";
  if (site.stale) return { text: `Stale snapshot ${at}`, kind: "stale" };
  return { text: `Snapshot ${at}`, kind: "snapshot" };
}

export function staleNote(site: Site): string {
  const since = site.meta ? longDate(site.meta.exported_at) : "";
  return `This snapshot is ${site.staleDays} ${site.staleDays === 1 ? "day" : "days"} old: the daily run has not completed since ${since}.`;
}

/** True on narrow screens, where charts use the compact layout of the mobile design. */
export function useCompact(): boolean {
  const query = "(max-width: 960px)";
  // Starts false like the server render, so hydration matches; the effect corrects it.
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setCompact(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return compact;
}
