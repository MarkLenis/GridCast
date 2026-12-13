// ECharts options for the site's charts, as pure functions of API answers.
import type { Forecast, History, HistoryDay, HistorySeries } from "./data";
import { C, FONT_BODY, FONT_HEADING } from "./theme";
import { clock, dowDate, mw, shortDate } from "./time";

type Window = { start: string; end: string; mean_p50_mw: number };
type Opt = Record<string, unknown>;

const AXIS_TEXT = { color: C.neutral700, fontFamily: FONT_BODY, fontSize: 13 };
const tooltipBox = {
  backgroundColor: C.bg,
  borderColor: C.neutral700,
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: C.text, fontFamily: FONT_BODY, fontSize: 13 },
  extraCssText: "border-radius:0;box-shadow:0 3px 10px rgba(43,43,45,.16);",
};
const big = (text: string) =>
  `<div style="font-family:${FONT_HEADING};font-weight:600;font-size:25px;line-height:1.1">${text}</div>`;
const quiet = (text: string) => `<div style="color:${C.neutral700}">${text}</div>`;

/** The flat tint that marks backtest days: the text colour at 6 %. */
export const BACKTEST_TINT = "rgba(29,31,32,0.06)";
/** The backtest label shows only where the tinted span is wide enough to hold it. */
export const showBacktestLabel = (fraction: number) => fraction >= 0.15;

/** A y range in whole thousands around the values, at least 6,000 MW tall. */
export function yRange(values: (number | null | undefined)[]): [number, number] {
  const known = values.filter((v): v is number => v != null && Number.isFinite(v));
  if (!known.length) return [6_000, 12_000];
  let low = Math.floor(Math.min(...known) / 1_000) * 1_000;
  let high = Math.ceil(Math.max(...known) / 1_000) * 1_000;
  if (high - low < 6_000) {
    const pad = (6_000 - (high - low)) / 2;
    low = Math.max(0, Math.floor((low - pad) / 1_000) * 1_000);
    high = low + Math.max(6_000, Math.ceil((high + pad - low) / 1_000) * 1_000);
  }
  // Three equal steps of whole thousands, so every grid line has a round label.
  const span = Math.ceil((high - low) / 3_000) * 3_000;
  high = low + span;
  return [low, high];
}

const yAxis = ([min, max]: [number, number]) => ({
  type: "value",
  min,
  max,
  interval: (max - min) / 3,
  axisLabel: {
    ...AXIS_TEXT,
    fontSize: 13,
    inside: true,
    verticalAlign: "bottom",
    padding: [0, 4, 1, 4],
    margin: -4,
    backgroundColor: C.bg,
    formatter: (v: number) => (v === max ? `${mw(v)} MW` : mw(v)),
  },
  splitLine: { lineStyle: { color: C.divider } },
  axisLine: { show: false },
  axisTick: { show: false },
  z: 5,
});

export function windowIndex(intervals: { interval_start: string }[], iso: string): number {
  const t = new Date(iso).getTime();
  return intervals.findIndex((i) => new Date(i.interval_start).getTime() === t);
}

export interface DayChartInput {
  forecast: Forecast;
  elia?: Forecast | null; // Elia's own forecast, when compared
  best?: Window | null;
  peak?: Window | null;
  ranked?: { best: Window[]; peak: Window[] }; // charging strip: every window, ranked
  compact?: boolean;
  bare?: boolean; // the strip: no band, no markers
}

/** Tomorrow's forecast: P50 with its P10-P90 band, windows to charge and to avoid. */
export function dayOption({ forecast, elia, best, peak, ranked, compact = false, bare = false }: DayChartInput): Opt {
  const rows = forecast.intervals;
  const n = rows.length;
  const labels = rows.map((r) => clock(r.interval_start));
  const degraded = forecast.degraded;
  const stroke = degraded ? C.neutral700 : C.accent700;
  const bandFill = degraded ? C.neutral600 : C.accent;
  const p50 = rows.map((r) => r.p50);
  const range = yRange(bare ? p50 : [...rows.map((r) => r.p10), ...rows.map((r) => r.p90), ...(elia?.intervals.map((r) => r.p50) ?? [])]);
  const iPeak = p50.indexOf(Math.max(...p50));
  const iLow = p50.indexOf(Math.min(...p50));

  // A thin bar for lower-ranked windows: best ones along the top, peaks along the bottom.
  const bar = (range[1] - range[0]) * (8 / 120);
  const area = (w: Window, fill: string, opacity: number, label?: string, y?: [number, number]) => {
    const a = windowIndex(rows, w.start);
    const b = Math.min(n - 1, a + Math.round((new Date(w.end).getTime() - new Date(w.start).getTime()) / 900_000) - 1);
    const rank = label != null && label.length < 3;
    return [
      {
        xAxis: a,
        ...(y ? { yAxis: y[0] } : {}),
        itemStyle: { color: fill, opacity },
        label: label
          ? {
              show: true,
              position: label === "Avoid" ? "insideBottom" : "insideTop",
              distance: rank ? 12 : 5,
              color: fill === C.tealFill ? C.tealText : C.amberText,
              fontFamily: rank ? FONT_HEADING : FONT_BODY,
              fontWeight: rank ? 600 : 500,
              fontSize: rank ? 16 : 13,
              formatter: label,
            }
          : { show: false },
      },
      { xAxis: b, ...(y ? { yAxis: y[1] } : {}) },
    ];
  };
  const areas: unknown[] = [];
  if (ranked) {
    // The first window fills the height; the others are a thin bar, with the rank on a clear span.
    const ranks = (list: Window[], fill: string, y: [number, number]) =>
      list.forEach((w, i) => {
        if (!i) return areas.push(area(w, fill, 0.6, "1"));
        areas.push(area(w, fill, 1, undefined, y));
        areas.push(area(w, fill, 0, String(i + 1)));
      });
    ranks(ranked.best, C.tealFill, [range[1] - bar, range[1]]);
    ranks(ranked.peak, C.amberFill, [range[0], range[0] + bar]);
  } else {
    if (best) areas.push(area(best, C.tealFill, 0.6, "Charge"));
    if (peak) areas.push(area(peak, C.amberFill, 0.6, compact ? undefined : "Avoid"));
  }

  const markLabel = (color: string) => ({
    show: !bare,
    color,
    fontFamily: FONT_BODY,
    fontWeight: 500,
    fontSize: 13,
    backgroundColor: C.bg,
    padding: [1, 4],
  });
  const series: unknown[] = [];
  if (!bare) {
    series.push(
      { name: "p10", type: "line", data: rows.map((r) => r.p10), stack: "band", symbol: "none", lineStyle: { width: 0 }, silent: true, tooltip: { show: false }, z: 1 },
      { name: "band", type: "line", data: rows.map((r) => r.p90 - r.p10), stack: "band", symbol: "none", lineStyle: { width: 0 }, areaStyle: { color: bandFill, opacity: 0.2 }, silent: true, tooltip: { show: false }, z: 1 },
    );
  }
  if (elia && !degraded) {
    series.push({ name: "Elia", type: "line", data: elia.intervals.map((r) => r.p50), symbol: "none", lineStyle: { color: C.neutral600, width: 1.25, type: [5, 4] }, z: 2 });
  }
  series.push({
    name: "P50",
    type: "line",
    data: p50,
    symbol: "none",
    lineStyle: { color: stroke, width: bare ? 1.5 : 2 },
    z: 3,
    markArea: { silent: true, data: areas },
    markPoint: bare
      ? undefined
      : {
          symbol: "rect",
          symbolSize: 8,
          data: [
            { coord: [iPeak, p50[iPeak]], itemStyle: { color: C.amber }, label: { ...markLabel(C.amberText), position: iPeak > n * 0.8 ? "left" : "right", formatter: compact ? `Peak ${mw(p50[iPeak])}` : `Peak ${mw(p50[iPeak])} MW · ${labels[iPeak]}` } },
            { coord: [iLow, p50[iLow]], itemStyle: { color: C.bg, borderColor: C.tealText, borderWidth: 1.5 }, label: { ...markLabel(C.tealText), position: iLow < n * 0.15 ? "right" : iLow > n * 0.85 ? "left" : "bottom", formatter: compact ? `Low ${mw(p50[iLow])}` : `Low ${mw(p50[iLow])} MW · ${labels[iLow]}` } },
          ],
        },
  });

  const ticks = new Set(labels.map((l, i) => (["00:00", "06:00", "12:00", "18:00"].includes(l) ? i : -1)).filter((i) => i >= 0));
  return {
    animation: false,
    grid: { left: 0, right: 0, top: bare ? 8 : 20, bottom: 28, containLabel: false },
    xAxis: {
      type: "category",
      data: labels,
      boundaryGap: false,
      axisLine: { lineStyle: { color: C.divider } },
      axisTick: { show: false },
      axisLabel: { ...AXIS_TEXT, interval: (i: number) => ticks.has(i) || i === n - 1, formatter: (v: string, i: number) => (i === n - 1 ? "24:00" : v), showMaxLabel: true, alignMaxLabel: "right", alignMinLabel: "left" },
    },
    yAxis: { ...yAxis(range), show: !bare, splitLine: { show: !bare, lineStyle: { color: C.divider } } },
    tooltip: bare
      ? { show: false }
      : {
          trigger: "axis",
          axisPointer: { type: "line", lineStyle: { color: C.text, width: 1 } },
          ...tooltipBox,
          formatter: (items: { dataIndex: number }[]) => {
            const i = items[0]?.dataIndex ?? 0;
            const r = rows[i];
            const e = elia && !degraded ? elia.intervals[i] : null;
            return quiet(labels[i]) + big(`${mw(r.p50)} MW`) + quiet(`P10–P90 ${mw(r.p10)}–${mw(r.p90)}`) + (e ? quiet(`Elia ${mw(e.p50)} MW`) : "");
          },
        },
    series,
  };
}


/** Dashed lines for lifecycle events, labelled horizontally and stacked from the bottom
 * as in the design; a label near the right edge sits left of its line. */
function eventMarks(points: { name: string; x: number | string; frac: number }[], low: number, high: number) {
  if (!points.length) return {};
  const step = (high - low) * 0.075;
  return {
    markLine: {
      silent: true,
      symbol: "none",
      lineStyle: { color: C.neutral700, type: "dashed", width: 1 },
      label: { show: false },
      data: points.map((p) => ({ xAxis: p.x })),
    },
    markPoint: {
      silent: true,
      symbol: "rect",
      symbolSize: 0,
      data: points.map((p, i) => ({
        coord: [p.x, low + step * (points.length - i)],
        label: {
          show: true,
          position: p.frac > 0.85 || (points[i + 1] && points[i + 1].frac - p.frac < 0.12) ? "left" : "right",
          distance: 4,
          color: C.neutral900,
          fontWeight: 500,
          fontFamily: FONT_BODY,
          fontSize: 13,
          backgroundColor: C.bg,
          padding: [1, 5],
          formatter: p.name,
        },
      })),
    },
  };
}

// --- past days -------------------------------------------------------------------

export const series = (h: History, key: string): HistorySeries | undefined => h.series.find((s) => s.key === key);

export interface Mark {
  day: string;
  label: string;
  short: string;
}

/** Index of the first step of a local day in a history answer. */
export function dayStart(h: History, day: string): number {
  const i = h.days.findIndex((d) => d.day === day);
  if (i < 0) return -1;
  return Math.round((i * h.timestamps.length) / h.days.length);
}

export interface PastInput {
  history: History;
  elia: boolean;
  marks: Mark[];
  compact?: boolean;
  highlight?: number | null; // index of a day in history.days, hovered in the MAE strip
}

/** Measured load against our forecast over past days; daily steps show mean and peak. */
export function pastOption({ history: h, elia, marks, compact = false, highlight = null }: PastInput): Opt {
  const daily = h.resolution === "day";
  const measured = series(h, "measured")!;
  const ours = series(h, "gridcast")!;
  const eliaDa = series(h, "elia_day_ahead")!;
  const x = h.timestamps.map((t) => new Date(t).getTime());
  const zip = (values: (number | null)[]) => values.map((v, i) => [x[i], v]);
  const all = [...measured.p50, ...ours.p50, ...(daily ? [...(measured.peak ?? []), ...(ours.peak ?? [])] : [...(ours.p10 ?? []), ...(ours.p90 ?? [])]), ...(elia ? eliaDa.p50 : [])];
  const range = yRange(all);
  const btDays = h.days.filter((d) => d.gridcast?.backtest);
  const lastBacktest = btDays.length ? h.days.lastIndexOf(btDays[btDays.length - 1]) : -1;
  const stepMs = x.length > 1 ? x[1] - x[0] : 86_400_000;
  const endOf = (i: number) => (i + 1 < x.length ? x[i + 1] : x[i] + stepMs);

  const s: unknown[] = [];
  if (!daily && ours.p10 && ours.p90) {
    s.push(
      { name: "p10", type: "line", data: zip(ours.p10), stack: "band", symbol: "none", lineStyle: { width: 0 }, silent: true, tooltip: { show: false }, connectNulls: false },
      { name: "band", type: "line", data: zip(ours.p90.map((v, i) => (v == null || ours.p10![i] == null ? null : v - ours.p10![i]!))), stack: "band", symbol: "none", lineStyle: { width: 0 }, areaStyle: { color: C.accent, opacity: 0.2 }, silent: true, tooltip: { show: false } },
    );
  }
  if (elia) s.push({ name: "Elia", type: "line", data: zip(eliaDa.p50), symbol: "none", lineStyle: { color: C.neutral600, width: 1.25, type: [5, 4] } });
  if (elia && daily) s.push({ name: "Elia peak", type: "line", data: zip(eliaDa.peak ?? []), symbol: "none", lineStyle: { color: C.neutral600, width: 1.25, type: [5, 4] } });
  if (daily) {
    s.push({ name: "Measured peak", type: "line", data: zip(measured.peak ?? []), symbol: "none", lineStyle: { color: C.text, width: 2 } });
    s.push({ name: "GridCast peak", type: "line", data: zip(ours.peak ?? []), symbol: "none", lineStyle: { color: C.accent500, width: 1.5 } });
  }
  const btEnd = lastBacktest >= 0 ? endOf(Math.round(((lastBacktest + 1) * x.length) / h.days.length) - 1) : null;
  const dayEdge = (i: number) => {
    const j = Math.round((i * x.length) / h.days.length);
    return j < x.length ? x[j] : endOf(x.length - 1);
  };
  s.push({
    name: "Measured",
    type: "line",
    data: zip(measured.p50),
    symbol: "none",
    lineStyle: { color: C.text, width: daily ? 2 : 2.75 },
    markArea:
      highlight != null && highlight < h.days.length
        ? { silent: true, itemStyle: { color: C.neutral300, opacity: 0.6 }, data: [[{ xAxis: dayEdge(highlight) }, { xAxis: dayEdge(highlight + 1) }]] }
        : undefined,
  });
  s.push({
    name: "GridCast",
    type: "line",
    data: zip(ours.p50),
    symbol: "none",
    lineStyle: { color: C.accent500, width: 1.5 },
    markArea:
      btEnd != null
        ? {
            silent: true,
            itemStyle: { color: BACKTEST_TINT },
            label: { show: showBacktestLabel((lastBacktest + 1) / h.days.length), position: "insideTopRight", color: C.neutral900, fontWeight: 500, fontFamily: FONT_BODY, fontSize: 13, formatter: daily || h.days.length > 7 ? "backtest" : "backtest, computed after the fact" },
            data: [[{ xAxis: x[0] }, { xAxis: btEnd }]],
          }
        : undefined,
    ...eventMarks(
      marks
        .filter((m) => dayStart(h, m.day) > 0)
        .map((m) => ({ name: compact ? m.short : m.label, x: x[dayStart(h, m.day)], frac: dayStart(h, m.day) / x.length })),
      range[0],
      range[1],
    ),
  });

  return {
    animation: false,
    grid: { left: 0, right: 0, top: 20, bottom: 28 },
    xAxis: {
      type: "time",
      min: x[0],
      max: endOf(x.length - 1),
      axisLine: { lineStyle: { color: C.divider } },
      axisTick: { show: false },
      splitLine: { show: false },
      axisLabel: {
        ...AXIS_TEXT,
        hideOverlap: true,
        formatter: (v: number) => (h.days.length <= 1 ? clock(new Date(v)) : shortDate(new Date(v))),
      },
      minInterval: h.days.length <= 1 ? 6 * 3_600_000 : 86_400_000,
    },
    yAxis: yAxis(range),
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: C.text, width: 1 } },
      ...tooltipBox,
      formatter: (items: { dataIndex: number }[]) => {
        const i = items[0]?.dataIndex ?? 0;
        const day = h.days[Math.min(h.days.length - 1, Math.floor((i * h.days.length) / x.length))];
        const when = daily ? dowDate(day.day + "T12:00:00Z") : `${dowDate(h.timestamps[i])} ${clock(h.timestamps[i])}`;
        const tag = day.gridcast?.backtest ? " · backtest" : "";
        const lines = [quiet(when + tag), big(`${mw(measured.p50[i])} MW measured`), quiet(`GridCast ${mw(ours.p50[i])} MW` + (!daily && ours.p10 ? ` (P10–P90 ${mw(ours.p10[i])}–${mw(ours.p90![i])})` : ""))];
        if (daily) lines.push(quiet(`Peak: measured ${mw(measured.peak?.[i])}, GridCast ${mw(ours.peak?.[i])} MW`));
        if (elia) lines.push(quiet(daily ? `Elia: mean ${mw(eliaDa.p50[i])}, peak ${mw(eliaDa.peak?.[i])} MW` : `Elia ${mw(eliaDa.p50[i])} MW`));
        return lines.join("");
      },
    },
    series: s,
  };
}

/** Daily MAE bars under the history chart: grey for backtest days, dark for live ones. */
export function maeStripOption(days: HistoryDay[], selected: number | null): Opt {
  const top = Math.max(600, ...days.map((d) => d.mae ?? 0));
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 2, bottom: 0 },
    xAxis: { type: "category", data: days.map((d) => d.day), show: false },
    yAxis: { type: "value", show: false, max: top },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: "rgba(212,212,215,.6)" } },
      ...tooltipBox,
      formatter: (items: { dataIndex: number }[]) => {
        const d = days[items[0]?.dataIndex ?? 0];
        return (
          quiet(dowDate(d.day + "T12:00:00Z") + (d.gridcast?.backtest ? " · backtest" : "")) +
          big(`MAE ${mw(d.mae)} MW`) +
          quiet(`${d.coverage == null ? "–" : Math.round(d.coverage * 100) + "%"} of measured load inside P10–P90`) +
          quiet(`Elia day-ahead MAE ${mw(d.elia_mae)} MW`)
        );
      },
    },
    series: [
      {
        type: "bar",
        barCategoryGap: days.length > 40 ? "15%" : "30%",
        data: days.map((d, i) => ({
          value: d.mae,
          itemStyle: { color: i === selected ? C.text : d.gridcast?.backtest ? C.neutral400 : C.neutral700 },
        })),
      },
    ],
  };
}

export interface QualityPoint {
  day: string;
  backtest: boolean;
  mae: number | null;
  elia: number | null;
  week: number | null;
  naive: number | null;
}

/** MAE per day of GridCast, Elia's day-ahead and week-ahead forecasts and the naive baseline. */
export function qualityOption(points: QualityPoint[], marks: Mark[], compact = false): Opt {
  const days = points.map((p) => p.day);
  const top = Math.max(800, Math.ceil(Math.max(...points.flatMap((p) => [p.mae ?? 0, p.elia ?? 0])) / 200) * 200);
  const lastBt = points.map((p) => p.backtest).lastIndexOf(true);
  const line = (key: "mae" | "elia" | "week" | "naive", color: string, width: number, dash?: number[]) => ({
    name: key,
    type: "line",
    data: points.map((p) => p[key]),
    // A line needs two days; until then each series shows its day as a dot.
    symbol: points.length < 2 ? "circle" : "none",
    symbolSize: 7,
    itemStyle: { color },
    connectNulls: false,
    lineStyle: { color, width, type: dash ?? "solid", cap: "round" },
  });
  const ours = line("mae", C.accent700, 2);
  return {
    animation: false,
    grid: { left: 0, right: 0, top: 20, bottom: 28 },
    xAxis: {
      type: "category",
      data: days,
      boundaryGap: true,
      axisLine: { lineStyle: { color: C.divider } },
      axisTick: { show: false },
      axisLabel: { ...AXIS_TEXT, hideOverlap: true, formatter: (d: string) => shortDate(d + "T12:00:00Z") },
    },
    yAxis: { ...yAxis([0, top]), interval: top / 2 },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: "rgba(212,212,215,.6)" } },
      ...tooltipBox,
      formatter: (items: { dataIndex: number }[]) => {
        const p = points[items[0]?.dataIndex ?? 0];
        return quiet(dowDate(p.day + "T12:00:00Z") + (p.backtest ? " · backtest" : "")) + big(`MAE ${mw(p.mae)} MW`) + quiet(`Elia day-ahead ${mw(p.elia)} · week-ahead ${mw(p.week)} · naive ${mw(p.naive)} MW`);
      },
    },
    series: [
      line("naive", C.neutral400, 1.5),
      line("week", C.neutral700, 1.5, [1, 4]),
      line("elia", C.neutral600, 1.25, [5, 4]),
      {
        ...ours,
        markArea:
          lastBt >= 0
            ? { silent: true, itemStyle: { color: BACKTEST_TINT }, label: { show: showBacktestLabel((lastBt + 1) / points.length), position: "insideTopRight", color: C.neutral900, fontWeight: 500, fontSize: 13, formatter: "backtest" }, data: [[{ xAxis: days[0] }, { xAxis: days[lastBt] }]] }
            : undefined,
        ...eventMarks(
          marks.filter((m) => days.indexOf(m.day) > 0).map((m) => ({ name: compact ? m.short : m.label, x: m.day, frac: days.indexOf(m.day) / days.length })),
          0,
          top,
        ),
      },
    ],
  };
}
