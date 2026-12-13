import { useEffect, useState } from "react";
import { Blueprint } from "../components/ui";
import { type Forecast, type History, get, paths, snapshotUrl } from "../lib/data";
import { ELIA_PORTAL, addDays, between, exportUrl, localDay } from "../lib/elia";
import { useSite } from "../lib/site";
import { stamp } from "../lib/time";
import { loadTomorrow } from "../lib/tomorrow";
import type { Prices } from "./Prices";

const CITE =
  "GridCast, github.com/MarkLenis/GridCast. Contains data from Elia Open Data (CC BY 4.0), Energy-Charts and Bundesnetzagentur | SMARD.de (CC BY 4.0) and Open-Meteo.com.";

type Rows = Record<string, string | number | null>[];

function toCsv(rows: Rows): string {
  if (!rows.length) return "";
  const cols = Object.keys(rows[0]);
  const cell = (v: unknown) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  return [cols.join(","), ...rows.map((r) => cols.map((c) => cell(r[c])).join(","))].join("\n") + "\n";
}

function download(name: string, body: string, type: string) {
  const url = URL.createObjectURL(new Blob([body], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

function useCopy(): [string | null, (key: string, text: string) => void] {
  const [copied, setCopied] = useState<string | null>(null);
  const copy = (key: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => undefined);
    setCopied(key);
    setTimeout(() => setCopied((c) => (c === key ? null : c)), 1_500);
  };
  return [copied, copy];
}

interface Source {
  key: string;
  name: string;
  what: string;
  step: string;
  since: string;
  delay: string;
  licence: string;
  /** Links straight to a file, or builders that produce one in the browser. */
  json: string | (() => Promise<unknown>);
  csv: string | (() => Promise<Rows>);
  url: string; // what Copy puts on the clipboard
}

function elia(dataset: string, select: string, where: string) {
  const params = { select, where, order_by: "datetime" };
  return { json: exportUrl(dataset, params, "json"), csv: exportUrl(dataset, params, "csv"), url: exportUrl(dataset, params, "csv") };
}

function sources(origin: string, forecastFile: string | null, historyFile: string | null, pricesFile: string | null): Source[] {
  const today = localDay(0);
  const last30 = between(addDays(today, -30), addDays(today, 2));
  const last7 = between(addDays(today, -7), addDays(today, 1));
  const abs = (f: string | null) => (f ? `${origin}${f}` : "");
  return [
    {
      key: "load-forecast",
      name: "Load forecast, GridCast",
      what: "P10, P50 and P90 for tomorrow",
      step: "15 min",
      since: "daily",
      delay: "issued every morning for the next day",
      licence: "CC BY 4.0",
      json: forecastFile ?? (() => get(paths.tomorrow)),
      csv: async () => (await get<Forecast>(paths.tomorrow)).intervals.map((r) => ({ interval_start_utc: r.interval_start, p10: r.p10, p50: r.p50, p90: r.p90 })),
      url: abs(forecastFile),
    },
    {
      key: "history",
      name: "Forecasts and measured load, 30 days",
      what: "GridCast, Elia day-ahead and week-ahead, naive, measured",
      step: "1 h",
      since: "30 days",
      delay: "updated daily",
      licence: "CC BY 4.0, Elia",
      json: historyFile ?? (() => get(paths.history(30, "hour"))),
      csv: async () => {
        const h = await get<History>(paths.history(30, "hour"));
        return h.timestamps.map((t, i) => Object.fromEntries([["ts_utc", t], ...h.series.map((s) => [s.key, s.p50[i]])]));
      },
      url: abs(historyFile),
    },
    {
      key: "load",
      name: "Measured load",
      what: "total load on the Belgian grid, Elia (ods001)",
      step: "15 min",
      since: "1 Jan 2015",
      delay: "about 45 min",
      licence: "CC BY 4.0, Elia",
      ...elia("ods001", "datetime,totalload,dayaheadforecast,weekaheadforecast", last30),
    },
    {
      key: "wind",
      name: "Wind, forecast and measured",
      what: "offshore and onshore by region, Elia (ods031)",
      step: "15 min",
      since: "2013",
      delay: "two days; ods086 for today",
      licence: "CC BY 4.0, Elia",
      ...elia("ods031", "datetime,offshoreonshore,region,gridconnectiontype,measured,dayahead11hforecast,weekaheadforecast,monitoredcapacity", last30),
    },
    {
      key: "solar",
      name: "Solar, forecast and measured",
      what: "by province, Elia (ods209)",
      step: "15 min",
      since: "26 Oct 2026",
      delay: "about 45 min",
      licence: "CC BY 4.0, Elia",
      ...elia("ods209", "datetime,region,gridconnectiontype,measured_upscaled,dayahead11hforecast,mostrecentforecast,monitoredcapacity", last30),
    },
    {
      key: "signal",
      name: "Tomorrow signal",
      what: "green, amber or red per hour",
      step: "1 h",
      since: "tomorrow",
      delay: "computed in your browser",
      licence: "CC BY 4.0",
      json: async () => (await loadTomorrow()).signal,
      csv: async () => {
        const s = (await loadTomorrow()).signal;
        return s ? s.hours.map((h) => ({ day: s.day, hour: h.hour, load_mw: h.load, offshore_mw: h.offshore, onshore_mw: h.onshore, solar_mw: h.solar, residual_mw: h.residual, level: h.level })) : [];
      },
      url: `${origin}/tomorrow`,
    },
    {
      key: "prices",
      name: "Day-ahead prices, zone BE",
      what: "Energy-Charts, SMARD.de",
      step: "15 min",
      since: "today",
      delay: "published by 13:15",
      licence: "CC BY 4.0",
      json: pricesFile ?? (() => get("/v1/prices/today")),
      csv: async () => {
        const p = await get<Prices>("/v1/prices/today");
        return p.timestamps.map((t, i) => ({ ts_utc: t, eur_mwh: p.price[i] }));
      },
      url: abs(pricesFile),
    },
    {
      key: "generation",
      name: "Generation by fuel",
      what: "Elia (ods201)",
      step: "15 min",
      since: "2024",
      delay: "about a day",
      licence: "CC BY 4.0, Elia",
      ...elia("ods201", "datetime,fueltypepublication,generatedpower", last7),
    },
    {
      key: "flows",
      name: "Cross-border flows",
      what: "five borders, Elia (ods026)",
      step: "15 min",
      since: "2015",
      delay: "about 30 min (ods160)",
      licence: "CC BY 4.0, Elia",
      ...elia("ods026", "datetime,controlarea,physicalflowatborder", last7),
    },
    {
      key: "carbon",
      name: "Carbon intensity",
      what: "production and consumption based, Elia (ods192)",
      step: "1 h",
      since: "2024",
      delay: "next day",
      licence: "CC BY 4.0, Elia",
      ...elia("ods192", "datetime,production,consumption", last30),
    },
  ];
}

export default function Data() {
  const site = useSite();
  const [copied, copy] = useCopy();
  const [files, setFiles] = useState<(string | null)[]>([null, null, null]);
  const [origin, setOrigin] = useState("");
  useEffect(() => {
    setOrigin(window.location.origin);
    Promise.all([snapshotUrl(paths.tomorrow), snapshotUrl(paths.history(30, "hour")), snapshotUrl("/v1/prices/today")]).then(setFiles);
  }, []);
  const list = sources(origin, ...(files as [string | null, string | null, string | null]));
  const open = async (s: Source, kind: "json" | "csv") => {
    const src = s[kind];
    if (typeof src === "string") {
      window.open(src, "_blank", "noopener");
      return;
    }
    const v = await src();
    if (kind === "json") download(`gridcast-${s.key}.json`, JSON.stringify(v, null, 1), "application/json");
    else download(`gridcast-${s.key}.csv`, toCsv(v as Rows), "text/csv");
  };
  const py = [
    "import pandas as pd, requests",
    "",
    `f = requests.get("${origin || "https://<site>"}${files[0] ?? "/data/forecasts/tomorrow.json"}").json()`,
    'df = pd.DataFrame(f["intervals"]).set_index("interval_start")',
    'df.index = pd.to_datetime(df.index).tz_convert("Europe/Brussels")',
    'print(f["target_day"], f["source"], f["model_version"])',
    'print(df["p50"].idxmin(), round(df["p50"].min()), "MW")',
  ].join("\n");
  const curl = `curl -O ${origin || "https://<site>"}${files[0] ?? "/data/forecasts/tomorrow.json"}`;

  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display">Download every series behind this site.</h1>
        <p className="lead">Free to reuse with attribution. Timestamps are UTC.</p>
      </div>

      <section className="stack gap-8">
        <table className="table responsive data-table">
          <thead>
            <tr>
              <th>Series</th>
              <th>Step</th>
              <th>Since</th>
              <th>Delay</th>
              <th>Licence</th>
              <th className="num">Download</th>
            </tr>
          </thead>
          <tbody>
            {list.map((s) => (
              <tr key={s.key}>
                <td>
                  <div>{s.name}</div>
                  <div className="small muted">{s.what}</div>
                </td>
                <td className="nowrap">{s.step}</td>
                <td className="nowrap">{s.since}</td>
                <td>{s.delay}</td>
                <td className="nowrap">{s.licence}</td>
                <td className="num nowrap">
                  <span className="dl-row">
                    <button type="button" className="btn btn-secondary btn-sm" onClick={() => open(s, "json")}>
                      JSON
                    </button>
                    <button type="button" className="btn btn-secondary btn-sm" onClick={() => open(s, "csv")}>
                      CSV
                    </button>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={!s.url} onClick={() => copy(s.key, s.url)}>
                      {copied === s.key ? "Copied" : "Copy link"}
                    </button>
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <span className="small muted">
          {site?.meta ? `Snapshot exported ${stamp(site.meta.exported_at)}. ` : ""}Elia series link to the <a href={ELIA_PORTAL}>Elia Open Data</a> export of the
          last days; widen the dates in the link for more.
        </span>
      </section>

      <div className="grid-2">
        <section className="stack gap-12">
          <h3 style={{ margin: 0, fontSize: 25 }}>How to cite</h3>
          <Blueprint className="kpi">
            <div className="row gap-16 start">
              <p className="grow" style={{ margin: 0 }} data-testid="cite">
                {CITE}
              </p>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => copy("cite", CITE)}>
                {copied === "cite" ? "Copied" : "Copy"}
              </button>
            </div>
          </Blueprint>
        </section>
        <section className="stack gap-12">
          <h3 style={{ margin: 0, fontSize: 25 }}>Through the API</h3>
          <Blueprint className="kpi">
            <p style={{ margin: 0 }}>
              Every JSON file here is the answer the GridCast API gives to the same request, so code written against the snapshot works against the live API. See the{" "}
              <a href="/system/api">API</a> page for routes and parameters.
            </p>
          </Blueprint>
        </section>
      </div>

      <section className="stack gap-12">
        <h3 style={{ margin: 0, fontSize: 25 }}>Example</h3>
        {[
          ["curl", curl],
          ["python", py],
        ].map(([k, code]) => (
          <Blueprint key={k} className="kpi">
            <div className="row gap-16 start">
              <pre className="code grow">{code}</pre>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => copy(k, code)}>
                {copied === k ? "Copied" : "Copy"}
              </button>
            </div>
          </Blueprint>
        ))}
      </section>
    </>
  );
}
