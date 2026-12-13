import { Fragment } from "react";
import { Blueprint, Empty } from "../components/ui";
import { type Model, type Status, paths } from "../lib/data";
import { ready, useData } from "../lib/site";
import { clock, dayDate, longDate, shortDate, versionLabel } from "../lib/time";

// The forecast for day D is issued at 09:00 Brussels on D-1 and may only use what was known then.
const CUTOFF = [
  { when: "D-2, before 22:00", what: "Last load reading used", note: "Elia's history feed settles in batches; later readings of D-2 are left out." },
  { when: "D-1, 09:00", what: "GridCast issues D", note: "Data cutoff. Backtests rebuild exactly this view of the data for every past day." },
  { when: "D-1, before 09:00", what: "Weather forecast for D", note: "Open-Meteo temperature issued before the cutoff, five cities weighted by population." },
  { when: "D-1, 18:00", what: "Elia's day-ahead forecast", note: "Nine hours later than ours. At 09:00 only Elia's week-ahead is there to compare." },
  { when: "D, 00:00–24:00", what: "Target day", note: "96 quarter-hours, 92 on the spring clock change, 100 in autumn." },
];

const SOURCES = [
  ["Elia ods001", "Measured total load, quarter-hourly, validated history", "2015", "Updates in batches"],
  ["Elia ods002", "Near-real-time load for today", "today", "Captured every evening, before its window resets at midnight"],
  ["Open-Meteo forecast", "Temperature for five Belgian cities", "Feb 2024", "Forecasts as issued, so training sees the errors forecasts had"],
  ["ERA5 reanalysis", "Temperature for the older training years", "until Feb 2024", "Fills the years before the forecast archive starts"],
];

const FLOW = [
  ["Raw archive", "Elia's JSON as received, in Blob Storage"],
  ["Contract", "Pandera checks before anything is stored"],
  ["PostgreSQL", "UTC; replaying a day updates rows, never duplicates"],
  ["Training snapshot", "Load and weather joined into Parquet"],
  ["Azure ML data asset", "Versioned by last complete day and content hash"],
];

const CONTRACT = [
  "Every interval on the 15-minute grid, each one once, resolution PT15M.",
  "Measured load between 3,000 and 20,000 MW; Elia's forecasts between 0 and 25,000 MW.",
  "No step other than 15 minutes, and no gap in measured load longer than 8 intervals (2 hours).",
  "Elia's day-ahead P10 never above its P90.",
  "Exactly the expected columns, in order. A slice that breaks any rule is not stored and the run fails.",
];

function Arrow() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--color-neutral-600)" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M5 12h14" />
      <path d="m12 5 7 7-7 7" />
    </svg>
  );
}

export default function DataLineage() {
  const status = useData<Status>(paths.status);
  const model = useData<Model>(paths.model);
  const meta = ready(model) ? (model.metadata as { rows?: number; trained_from?: string; trained_through?: string; history_sha256?: string; config?: { feature_set?: string; calibration_days?: number } }) : null;

  let head = "Loading…";
  if (ready(status)) head = status.latest_measured ? `Load measured up to ${clock(status.latest_measured)} on ${shortDate(status.latest_measured)}.` : "No load has been measured yet.";
  else if (status instanceof Error) head = "Where the data comes from.";

  return (
    <>
      <div className="stack gap-16 start">
        <h1 className="display" data-testid="headline">
          {head}
        </h1>
        <p className="lead" style={{ maxWidth: 760 }}>
          Every reading is archived as received, checked against a contract and stored once. Training reads a versioned snapshot, and a forecast only uses what was known at 09:00 the day before.
          {ready(status) && (status.load_fresh ? " The newest reading is on time." : " The newest reading is late: the watchdog flags it.")}
        </p>
      </div>

      <section className="stack gap-12">
        <h3 style={{ margin: 0 }}>What the model knows at 09:00</h3>
        <div className="cutoff" data-testid="cutoff">
          {CUTOFF.map((c, i) => (
            <div key={c.when} className={i === 1 ? "now" : undefined}>
              <span className="small muted">{c.when}</span>
              <b>{c.what}</b>
              <span className="sm muted">{c.note}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="stack gap-12">
        <h3 style={{ margin: 0 }}>Sources</h3>
        <table className="table responsive source-table">
          <thead>
            <tr>
              <th>Source</th>
              <th>What</th>
              <th>Since</th>
              <th>How it is read</th>
            </tr>
          </thead>
          <tbody>
            {SOURCES.map(([s, what, since, how]) => (
              <tr key={s}>
                <td className="nowrap" style={{ fontWeight: 500 }}>
                  {s}
                </td>
                <td>{what}</td>
                <td className="nowrap">{since}</td>
                <td>{how}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="stack gap-12">
        <h3 style={{ margin: 0 }}>From reading to training data</h3>
        <div className="arch-steps" data-testid="lineage">
          {FLOW.map(([t, s], i) => (
            <Fragment key={t}>
              {i > 0 && <Arrow />}
              <Blueprint className="arch-step">
                <b>{t}</b>
                <span>{s}</span>
              </Blueprint>
            </Fragment>
          ))}
        </div>
      </section>

      <div className="grid-2" style={{ gap: 40 }}>
        <section>
          <h3 style={{ margin: "0 0 10px" }}>Data contract</h3>
          <ol className="gate">
            {CONTRACT.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ol>
        </section>
        <section>
          <h3 style={{ margin: "0 0 10px" }}>Training data of the serving model</h3>
          {meta ? (
            <dl className="facts" data-testid="training-data">
              <dt>Model</dt>
              <dd>
                {ready(model) ? versionLabel(model.version) : "–"}, feature set {meta.config?.feature_set ?? "–"}
              </dd>
              <dt>Target days</dt>
              <dd>
                {meta.trained_from && meta.trained_through
                  ? `${longDate(dayDate(meta.trained_from))} ${meta.trained_from.slice(0, 4)} to ${longDate(dayDate(meta.trained_through))} ${meta.trained_through.slice(0, 4)}`
                  : "–"}
              </dd>
              <dt>Rows</dt>
              <dd>{meta.rows ? `${meta.rows.toLocaleString("en-US")} quarter-hours` : "–"}</dd>
              <dt>Interval calibration</dt>
              <dd>last {meta.config?.calibration_days ?? 28} training days</dd>
              <dt>Snapshot hash</dt>
              <dd>
                <code>{meta.history_sha256 ? `sha256:${meta.history_sha256.slice(0, 12)}…` : "–"}</code>
              </dd>
            </dl>
          ) : (
            <Empty>{model instanceof Error ? "The serving model is not available right now." : "Loading…"}</Empty>
          )}
          <p className="sm muted" style={{ margin: "12px 0 0" }}>
            Registry tags tie every version to its data asset, commit and Azure ML job, so each model leads back to the rows it learned from.
          </p>
        </section>
      </div>
    </>
  );
}
