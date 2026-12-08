// Wording shared by several pages, derived from API answers.
import type { Decision, Forecast } from "./data";
import { clock, dayDate, longDate, shortDate, versionLabel } from "./time";

/** "18:15", or "24:00" when a window ends at the next midnight. */
export function windowClock(iso: string, targetDay: string): string {
  const local = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date(iso));
  return local > targetDay && clock(iso) === "00:00" ? "24:00" : clock(iso);
}

export const windowRange = (w: { start: string; end: string }, day: string) =>
  `${windowClock(w.start, day)}–${windowClock(w.end, day)}`;

export function chartTitle(f: Forecast): string {
  if (!f.degraded && f.source === "model") return `GridCast model ${versionLabel(f.model_version)} forecast`;
  if (f.source === "elia") return "Elia day-ahead forecast";
  if (f.source === "naive") return "Naive baseline forecast";
  return `GridCast model ${versionLabel(f.model_version)} forecast`;
}

/** Where the numbers come from: source, version, issue day, and the interval count on clock-change days. */
export function passport(f: Forecast): string {
  const what = f.source === "model" ? `Source model · version ${versionLabel(f.model_version)}` : `Source ${f.source} · ${f.model_version.replace(/_/g, "-")}`;
  const issued = f.issued_at ? ` · issued ${shortDate(f.issued_at)}` : "";
  const n = f.intervals.length;
  return what + issued + (n !== 96 ? ` · ${n} intervals` : "") + (f.degraded ? " · degraded" : "");
}

export function degradedNote(f: Forecast): string {
  if (f.source === "elia") return "Showing Elia's day-ahead forecast — our model is unavailable.";
  if (f.source === "naive") return "Showing a naive baseline (the same slot a week earlier) — our model is unavailable.";
  return "Showing an older forecast from our model — the current one is unavailable.";
}

export const dayLabel = (day: string) => longDate(dayDate(day));

// --- decisions -------------------------------------------------------------------

const KIND: Record<string, string> = {
  gate_passed: "Passed gate",
  gate_rejected: "Rejected at gate",
  registered: "Registered",
  promoted: "Promoted",
  rolled_back: "Rolled back",
};

const REASON_FAILED: Record<string, string> = {
  sane_output: "Output breaks the forecast contract",
  beats_naive: "No skill against the naive baseline",
  calibrated_interval: "Coverage outside the gate range",
  not_worse_than_champion: "Above the champion's MAE limit",
};

const pretty = (s: string) =>
  s
    .replace(/P10-P90/g, "P10–P90")
    .replace(/(\d)\.\.(\d)/g, "$1–$2")
    .replace(/\bvs\b/g, "against");

export interface DecisionRow {
  date: string;
  decision: string;
  model: string;
  numbers: string;
  reason: string;
  url: string | null;
}

/** A journal entry as the Decisions table shows it. */
export function decisionRow(d: Decision): DecisionRow {
  const match = /^([a-z_]+): (.*)$/.exec(d.summary);
  const check = match?.[1] ?? "";
  let numbers = pretty(match ? match[2] : d.summary);
  let reason = "";
  if (d.kind === "gate_rejected") reason = REASON_FAILED[check] ?? "A gate check failed";
  else if (d.kind === "gate_passed") {
    if (numbers === "no champion yet") {
      reason = "First model, no champion to beat";
      const n = (d.detail as { numbers?: Record<string, number> }).numbers;
      numbers = n?.mae_model != null ? `Backtest MAE ${n.mae_model.toFixed(1)} MW` : "";
    } else reason = check === "not_worse_than_champion" ? "Within the champion's MAE limit" : "Every check passed";
  }
  const version = d.model_version ? versionLabel(d.model_version) : null;
  // Features name the model family (v2); the version is the registry's number, once registered.
  const model = d.features ? `${d.features}${version && version !== d.features ? `, registered ${version}` : ""}` : (version ?? "–");
  return { date: shortDate(d.decided_at), decision: KIND[d.kind] ?? d.kind, model, numbers, reason, url: d.run_url };
}

// --- API samples -----------------------------------------------------------------

/** A response shortened for reading: the first item of each list, then "… N more";
 * decimals rounded to one place. */
export function sampleJson(value: unknown, indent = ""): string {
  const next = indent + "  ";
  if (Array.isArray(value)) {
    if (!value.length) return "[]";
    const items = [next + sampleJson(value[0], next)];
    if (value.length > 1) items.push(`${next}… ${value.length - 1} more`);
    return `[\n${items.join(",\n")}\n${indent}]`;
  }
  if (value && typeof value === "object") {
    const entries = Object.entries(value);
    if (!entries.length) return "{}";
    return `{\n${entries.map(([k, v]) => `${next}${JSON.stringify(k)}: ${sampleJson(v, next)}`).join(",\n")}\n${indent}}`;
  }
  if (typeof value === "number" && !Number.isInteger(value)) return String(Math.round(value * 10) / 10);
  return JSON.stringify(value) ?? "null";
}
