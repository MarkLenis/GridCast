// Lifecycle events drawn as dashed lines on charts of past days.
import type { Decision } from "./data";
import type { Mark } from "./charts";
import { versionLabel } from "./time";

const localDay = (iso: string) => new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels" }).format(new Date(iso));

/** The day the daily cycle started, then every promotion and rollback. */
export function lifecycleMarks(liveSince: string | null | undefined, decisions: Decision[]): Mark[] {
  const marks: Mark[] = [];
  if (liveSince) marks.push({ day: liveSince, label: "daily started", short: "start" });
  for (const d of [...decisions].sort((a, b) => a.decided_at.localeCompare(b.decided_at))) {
    const v = versionLabel(d.features ?? d.model_version);
    // A decision changes what is served from the next day on.
    const next = new Date(new Date(d.decided_at).getTime() + 86_400_000).toISOString();
    if (d.kind === "promoted") marks.push({ day: localDay(next), label: `${v} promoted`, short: v });
    if (d.kind === "rolled_back") marks.push({ day: localDay(next), label: `rolled back to ${v}`, short: v });
  }
  return marks;
}
