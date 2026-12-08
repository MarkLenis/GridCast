import { useSite } from "../lib/site";
import { versionLabel } from "../lib/time";

/** Attribution: which forecast is shown, and where the training data comes from. */
export default function Footer() {
  const site = useSite();
  let line = "Forecast by GridCast (LightGBM, trained in Azure ML).";
  if (site?.degraded) {
    const source = site.forecast?.source === "naive" ? "a naive baseline" : "Elia day-ahead";
    line = `Forecast: ${source} (our model unavailable).`;
  } else if (site?.version) {
    line = `Forecast by GridCast model ${versionLabel(site.version)} (LightGBM, trained in Azure ML).`;
  }
  return (
    <footer className="footer">
      <div data-testid="foot-line">{line}</div>
      <div>
        Training data: measured grid load from <a href="https://opendata.elia.be">Elia Open Data</a> (CC BY 4.0). Not
        affiliated with or endorsed by Elia.
      </div>
    </footer>
  );
}
