import { modeLabel, useSite } from "../lib/site";

/** Live, snapshot (with its time), stale snapshot or degraded, in the navigation bar. */
export default function ModeBadge() {
  const site = useSite();
  if (!site) return <span className="mode" aria-busy="true"><i /><span>Connecting…</span></span>;
  const { text, kind } = modeLabel(site);
  return (
    <span className={`mode ${kind}`} data-mode={kind}>
      <i />
      <span>{text}</span>
    </span>
  );
}
