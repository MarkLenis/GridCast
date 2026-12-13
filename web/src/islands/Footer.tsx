import { useSite } from "../lib/site";

/** Attribution: which forecast is shown, and where the data comes from. */
export default function Footer({ short = false }: { short?: boolean }) {
  const site = useSite();
  let line = "Forecast by GridCast (LightGBM, trained in Azure ML).";
  if (site?.degraded) {
    const source = site.forecast?.source === "naive" ? "a naive baseline" : "Elia day-ahead";
    line = `Forecast: ${source} (our model unavailable).`;
  }
  if (short)
    return (
      <footer className="footer">
        <div>{line}</div>
        <div>Data: Elia Open Data, CC BY 4.0. Weather: Open-Meteo.</div>
        <div>Code: github.com/MarkLenis/GridCast</div>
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
        Weather: <a href="https://open-meteo.com">Open-Meteo</a>. Code: <a href="https://github.com/MarkLenis/GridCast">github.com/MarkLenis/GridCast</a>, a course
        project in MLOps.
      </div>
    </footer>
  );
}
