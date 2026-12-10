// One data layer for both modes: the live API through the site's proxy (/api/...),
// or the snapshot the daily run exports (/data/...), chosen once per page load.
import type { components } from "./api";

type S = components["schemas"];
export type Forecast = S["ForecastOut"];
export type Windows = S["ChargingWindowsOut"];
export type WindowMetrics = S["WindowMetricsOut"];
export type History = S["HistoryOut"];
export type HistorySeries = S["HistorySeries"];
export type HistoryDay = S["HistoryDay"];
export type DailyMetrics = S["DailyMetricsOut"];
export type DayMetrics = S["DayMetricsOut"];
export type Runs = S["RunsOut"];
export type WorkflowRun = S["WorkflowRunOut"];
export type Status = S["StatusOut"];
export type Decisions = S["DecisionsOut"];
export type Decision = S["DecisionOut"];
export type Model = S["ModelOut"];

export type Mode = "live" | "snapshot";
export interface Meta {
  exported_at: string;
  generated_for: string;
  serving_model: string | null;
  files: number;
  missing: Record<string, string>;
}

const TIMEOUT_MS = 2_000;
const API = "/api";
const SNAPSHOT = "/data";

export class NotAvailable extends Error {}

async function fetchJson<T>(url: string, timeout = TIMEOUT_MS): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    // The snapshot changes after every daily run: always revalidate, never show a stale copy.
    const response = await fetch(url, {
      cache: "no-cache",
      signal: controller.signal,
      headers: { accept: "application/json" },
    });
    if (!response.ok) throw new NotAvailable(`${url}: HTTP ${response.status}`);
    return (await response.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

let modePromise: Promise<Mode> | null = null;
let indexPromise: Promise<Record<string, string>> | null = null;
let metaPromise: Promise<Meta | null> | null = null;
const cache = new Map<string, Promise<unknown>>();

/** Live when the proxy reaches the API's /healthz within the timeout; checked once. */
export function mode(): Promise<Mode> {
  modePromise ??= fetchJson<{ status: string }>(`${API}/healthz`)
    .then((h) => (h.status === "ok" ? "live" : "snapshot") as Mode)
    .catch(() => "snapshot" as Mode);
  return modePromise;
}

export function snapshotMeta(): Promise<Meta | null> {
  metaPromise ??= fetchJson<Meta>(`${SNAPSHOT}/meta.json`, 10_000).catch(() => null);
  return metaPromise;
}

function snapshotIndex(): Promise<Record<string, string>> {
  indexPromise ??= fetchJson<Record<string, string>>(`${SNAPSHOT}/index.json`, 10_000).catch(() => ({}));
  return indexPromise;
}

/** The snapshot file for an API request, or null when the snapshot does not hold it. */
export async function snapshotUrl(path: string): Promise<string | null> {
  const file = (await snapshotIndex())[path];
  return file ? `${SNAPSHOT}/${file}` : null;
}

async function load<T>(path: string): Promise<T> {
  if ((await mode()) === "live") {
    try {
      return await fetchJson<T>(`${API}${path}`, 10_000);
    } catch {
      // The API went away after the health check: fall through to the snapshot.
    }
  }
  const url = await snapshotUrl(path);
  if (!url) throw new NotAvailable(`not in the snapshot: ${path}`);
  return fetchJson<T>(url, 10_000);
}

/** GET an API path such as `/v1/history?days=7&resolution=15min`; cached per page. */
export function get<T>(path: string): Promise<T> {
  if (!cache.has(path)) cache.set(path, load<T>(path));
  return cache.get(path) as Promise<T>;
}

export const paths = {
  tomorrow: "/v1/forecasts/tomorrow",
  elia: "/v1/forecasts/tomorrow/elia",
  windows: (hours: number) => `/v1/charging-windows/tomorrow?hours=${hours}&count=3`,
  windowMetrics: (hours: number) => `/v1/metrics/charging-windows?days=14&hours=${hours}`,
  history: (days: number | null, resolution: "15min" | "hour" | "day") =>
    days == null ? `/v1/history?resolution=day` : `/v1/history?days=${days}&resolution=${resolution}`,
  daily: "/v1/metrics/daily",
  runs: "/v1/runs?days=30",
  status: "/v1/status",
  decisions: "/v1/decisions",
  model: "/v1/model",
};

/** For tests: forget the mode and everything fetched. */
export function resetData() {
  modePromise = indexPromise = metaPromise = null;
  cache.clear();
}
