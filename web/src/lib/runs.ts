// The run grid on the System page: one cell per workflow and UTC day.
import type { WorkflowRun } from "./data";

export const WORKFLOWS = ["daily", "train", "watchdog"];

export interface Cell {
  workflow: string;
  day: string; // UTC day, "YYYY-MM-DD"
  status: "ok" | "fail" | null;
  run: WorkflowRun | null; // the latest run that day
}

const utcDay = (iso: string) => iso.slice(0, 10);

export function addDays(day: string, n: number): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
}

/** Rows of `days` cells ending on `last`; a day with any failed run is a failure. */
export function runGrid(runs: WorkflowRun[], last: string, days: number): { workflow: string; cells: Cell[] }[] {
  const names = [...WORKFLOWS, ...new Set(runs.map((r) => r.workflow).filter((w) => !WORKFLOWS.includes(w)))];
  const dayList = Array.from({ length: days }, (_, i) => addDays(last, i - days + 1));
  return names.map((workflow) => ({
    workflow,
    cells: dayList.map((day) => {
      const mine = runs.filter((r) => r.workflow === workflow && utcDay(r.started_at) === day).sort((a, b) => a.started_at.localeCompare(b.started_at));
      const status = !mine.length ? null : mine.some((r) => r.status !== "ok") ? "fail" : "ok";
      return { workflow, day, status, run: mine[mine.length - 1] ?? null };
    }),
  }));
}

export function duration(run: WorkflowRun): string {
  const s = Math.max(0, Math.round((Date.parse(run.finished_at) - Date.parse(run.started_at)) / 1000));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} min ${s % 60} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** What the run did, or why it failed. */
export function runNote(run: WorkflowRun): string {
  const failed = run.steps.find((s) => s.status !== "ok");
  if (failed) return `${failed.command} failed${failed.error ? `: ${failed.error}` : "."}`;
  const steps = [...new Set(run.steps.map((s) => s.command))];
  return steps.length ? `${steps.join(", ")}.`.replace(/^./, (c) => c.toUpperCase()) : "Succeeded.";
}
