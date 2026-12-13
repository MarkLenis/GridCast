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
        <div>Data: Elia Open Data, Energy-Charts and SMARD.de, CC BY 4.0.</div>
        <div>Weather: Open-Meteo.</div>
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
        Prices: <a href="https://energy-charts.info">Energy-Charts</a> and <a href="https://www.smard.de">SMARD.de</a>, CC BY 4.0.
        Weather: <a href="https://open-meteo.com">Open-Meteo</a>.
      </div>
    </footer>
  );
}
