import { useSite } from "../lib/site";
import { versionLabel } from "../lib/time";

/** Attribution: which forecast is shown, and where the data comes from. */
export default function Footer({ short = false }: { short?: boolean }) {
  const site = useSite();
  let line = "Forecast by GridCast (LightGBM, trained in Azure ML).";
  if (site?.degraded) {
    const source = site.forecast?.source === "naive" ? "a naive baseline" : "Elia day-ahead";
    line = `Forecast: ${source} (our model unavailable).`;
  } else if (site?.version) {
    line = `Forecast by GridCast model ${versionLabel(site.version)} (LightGBM, trained in Azure ML).`;
  }
  if (short)
    return (
      <footer className="footer">
        <div>{line}</div>
        <div>Data: Elia Open Data and Open-Meteo, both CC BY 4.0.</div>
      </footer>
    );
  return (
    <footer className="footer">
      <div data-testid="foot-line">{line}</div>
      <div>
        Grid data: <a href="https://opendata.elia.be">Elia Open Data</a>, CC BY 4.0. Not affiliated with or endorsed by
        Elia.
      </div>
      <div>
        Weather: <a href="https://open-meteo.com">Open-Meteo</a>, CC BY 4.0.
      </div>
    </footer>
  );
}
