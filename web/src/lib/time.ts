// Everything on screen is Europe/Brussels; the data is UTC.
export const TZ = "Europe/Brussels";

const hm = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const dayMonth = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, day: "numeric", month: "short" });
const longDay = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, weekday: "long", day: "numeric", month: "long" });
const shortDow = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, weekday: "short", day: "numeric", month: "short" });

/** "18:15" in Brussels. */
export const clock = (iso: string | Date) => hm.format(new Date(iso));
/** "7 Dec" in Brussels. */
export const shortDate = (iso: string | Date) => dayMonth.format(new Date(iso));
/** "Wednesday 9 December". */
export const longDate = (iso: string | Date) => longDay.format(new Date(iso)).replace(",", "");
/** "Mon 7 Dec". */
export const dowDate = (iso: string | Date) => shortDow.format(new Date(iso)).replace(",", "");
/** "7 Dec 06:15" in Brussels. */
export const stamp = (iso: string | Date) => `${shortDate(iso)} ${clock(iso)}`;

/** A local calendar day "YYYY-MM-DD" as a Date at noon UTC, safe for date-only formatting. */
export const dayDate = (day: string) => new Date(`${day}T12:00:00Z`);

/** Whole days between two local days "YYYY-MM-DD". */
export const daysBetween = (a: string, b: string) =>
  Math.round((dayDate(b).getTime() - dayDate(a).getTime()) / 86_400_000);

export const mw = (v: number | null | undefined) =>
  v == null || Number.isNaN(v) ? "–" : Math.round(v).toLocaleString("en-US");
export const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v * 100)}%`);
export const signed = (v: number | null | undefined) =>
  v == null ? "–" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}`;

const offsetFmt = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, timeZoneName: "shortOffset" });
/** Brussels' offset on a day, "UTC+1" or "UTC+2". */
export function utcOffset(day: string): string {
  const name = offsetFmt.formatToParts(dayDate(day)).find((p) => p.type === "timeZoneName")?.value ?? "GMT+1";
  return name.replace("GMT", "UTC");
}

/** A feature set reads "v2"; a registry version (a bare number) reads "gridcast:3", as in Azure ML,
 * so the two never look alike. */
export const versionLabel = (v: string | null | undefined) => (v == null ? "–" : /^\d+$/.test(v) ? `gridcast:${v}` : v);
