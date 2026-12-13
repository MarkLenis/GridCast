import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { mockElia } from "./elia-mock";

// The sample snapshot is exported for this moment (see the web workflow).
const NOW = new Date("2026-12-08T10:00:00Z");
const PAGES = ["/", "/now", "/now/borders", "/quality", "/quality/model", "/pipeline", "/pipeline/data", "/pipeline/releases", "/pipeline/architecture", "/developers", "/developers/downloads"];
// The nav's badge comes first; the phone menu holds a second one.
const badge = (page: Page) => page.locator("[data-mode]").first();

async function open(page: Page, path: string, now = NOW, elia: "ok" | "down" = "ok") {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => {
    // The API is off: the health check's 404 is expected, and so are Elia's 503s when it is down.
    if (m.type() === "error" && !m.text().includes("404") && !(elia === "down" && m.text().includes("503"))) errors.push(m.text());
  });
  await page.clock.setFixedTime(now);
  await mockElia(page, now, elia);
  await page.goto(path);
  await expect(badge(page)).toBeVisible();
  return errors;
}

for (const path of PAGES) {
  test(`${path} works from the snapshot alone`, async ({ page }) => {
    const errors = await open(page, path);
    await expect(badge(page)).toHaveText(/^Snapshot \d+ Dec \d\d:\d\d$/);
    await expect(page.getByTestId("foot-line")).toHaveText("Forecast by GridCast (LightGBM, trained in Azure ML).");
    await expect(page.locator("main .footer")).toContainText("Not affiliated with or endorsed by Elia.");
    await expect(page.getByText("Loading…")).toHaveCount(0);
    // Nothing runs off the side of a phone.
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    expect(errors).toEqual([]);
  });
}

test("home leads with the charging window and shows the signal below", async ({ page }) => {
  await open(page, "/");
  const headline = page.getByTestId("headline");
  await expect(headline).toHaveText(/^Tomorrow, charge between \d\d:\d\d and \d\d:\d\d\.$/);
  await expect(page.getByTestId("home-strip")).toContainText(/\d+ Green/);
  await expect(page.getByTestId("best-window")).toHaveCount(3);
  await expect(page.getByTestId("peak-window")).toHaveCount(3);
  // The session length moves the headline.
  const three = await headline.textContent();
  await page.getByRole("button", { name: "6 h", exact: true }).click();
  await expect(headline).not.toHaveText(three ?? "");
  // The snapshot time is in the nav only.
  await expect(page.getByTestId("status-bar")).not.toContainText("Snapshot");
  const status = page.getByTestId("status-bar");
  await expect(status).toContainText(/days? without manual intervention · charging window hit on \d+ of the last 14 days/);
  for (const [name, href] of [["Quality", "/quality"], ["Pipeline", "/pipeline"], ["API", "/developers"]])
    await expect(page.locator("a.card-link").filter({ hasText: new RegExp(`^${name}`) })).toHaveAttribute("href", href);
});
test("home holds the strip's place while Elia loads and keeps the signal for the next visit", async ({ page }) => {
  await page.clock.setFixedTime(NOW);
  await mockElia(page, NOW);
  // Elia is slow: the strip's place is held until its answer lands.
  await page.route("https://opendata.elia.be/**", async (route) => {
    await new Promise((r) => setTimeout(r, 1_500));
    await route.fallback();
  });
  await page.goto("/");
  await expect(page.getByTestId("home-strip-loading")).toBeVisible();
  await expect(page.getByTestId("home-strip")).toContainText(/\d+ Green/);
  const counts = await page.getByTestId("home-strip").locator(".strip-legend").textContent();
  // On the next visit the same forecast's signal comes from the browser, with no request to Elia.
  let asked = 0;
  await page.route("https://opendata.elia.be/**", (route) => {
    asked += 1;
    return route.abort();
  });
  await page.reload();
  await expect(page.getByTestId("home-strip").locator(".strip-legend")).toHaveText(counts ?? "");
  expect(asked).toBe(0);
});

test("without Elia home falls back to the charging window", async ({ page }) => {
  const errors = await open(page, "/", NOW, "down");
  await expect(page.getByTestId("headline")).toHaveText(/^Tomorrow, charge between \d\d:\d\d and \d\d:\d\d\.$/);
  await expect(page.getByText(/wind and solar forecasts could not be loaded/)).toBeVisible();
  await expect(page.getByTestId("home-strip")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("old addresses lead to the new pages", async ({ page }) => {
  for (const [from, to] of [
    ["/tomorrow/charging", "/"],
    ["/forecast/quality", "/quality"],
    ["/model", "/quality/model"],
    ["/data", "/developers/downloads"],
    ["/system", "/pipeline"],
    ["/system/api", "/developers"],
  ]) {
    await page.goto(from);
    await expect(page).toHaveURL(new RegExp(`${to}$`));
  }
});

test("downloads list every series with a citation", async ({ page }) => {
  await open(page, "/developers/downloads");
  await expect(page.locator(".data-table tbody tr")).toHaveCount(9);
  await expect(page.getByTestId("cite")).toContainText("Contains data from Elia Open Data (CC BY 4.0)");
});

test("quality says how many days are backtest", async ({ page }) => {
  await open(page, "/quality");
  await expect(page.getByTestId("headline")).toHaveText(/^Mean error \d+ MW over the last 30 days\.$/);
  await expect(page.getByTestId("period-note")).toHaveText(/^Includes \d+ backtest days? from before 12 Nov/);
  await expect(page.getByText(/^Elia's week-ahead forecast, the one available when ours is issued: \d+ MW/)).toBeVisible();
  await expect(page.getByTestId("strip-note")).toHaveText(/^Live: mean \d+ MW over \d+ days\. Backtest: \d+ MW over \d+ days$/);
  await expect(page.getByTestId("window-track")).toContainText(/\d+ of \d+/);
  await page.getByRole("button", { name: "All", exact: true }).click();
  await expect(page.getByTestId("headline")).toHaveText(/over \d+ days\.$/);
  await expect(page.getByTestId("strip-note")).toHaveText(/over \d+ days$/);
});

test("the API page shows a sample answer for each route", async ({ page }) => {
  await open(page, "/developers");
  await expect(page.getByTestId("api-sample")).toContainText('"intervals": [');
  await expect(page.getByTestId("api-sample")).toContainText("… 95 more");
  await page.getByRole("tab", { name: "/v1/decisions" }).click();
  await expect(page.getByTestId("api-path")).toHaveText("GET /v1/decisions");
  await expect(page.getByTestId("api-sample")).toContainText('"decisions": [');
  await page.getByRole("tab", { name: "/v1/metrics/summary" }).click();
  await expect(page.getByTestId("api-sample")).toContainText("the snapshot does not hold this route");
});

test("the model page compares every version on the backtest", async ({ page }) => {
  await open(page, "/quality/model");
  await expect(page.getByTestId("headline")).toHaveText("v2 is serving, on feature set v2.");
  await expect(page.getByTestId("versions")).toContainText("v2 · serving");
  await expect(page.getByTestId("versions")).toContainText("v1.1 · passed the gate");
});

test("the phone menu lists every page", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "the menu is for phones");
  await open(page, "/");
  await page.getByLabel("Menu").click();
  await expect(page.getByRole("link", { name: "Architecture" })).toBeVisible();
  await page.getByRole("link", { name: "Architecture" }).click();
  await expect(page).toHaveURL(/\/pipeline\/architecture$/);
});

test("pipeline shows runs, and releases show decisions with their checks", async ({ page }) => {
  await open(page, "/pipeline");
  await expect(page.getByTestId("headline")).toHaveText("22 days without manual intervention.");
  await expect(page.getByTestId("run-title")).toHaveText("daily · succeeded");
  await open(page, "/pipeline/releases");
  await expect(page.getByTestId("headline")).toHaveText("v2 is serving, on feature set v2.");
  await expect(page.getByTestId("release-path")).toContainText("Canary on AKS");
  const decisions = page.getByTestId("decisions");
  await expect(decisions).toContainText("Rejected at gate");
  const passed = decisions.locator("details.decision").filter({ hasText: "Passed gate" }).first();
  await passed.locator("summary").click();
  await expect(passed.locator("ul.checks li").first()).toBeVisible();
  await expect(page.getByText(/^Last promotion · 25 Nov/)).toBeVisible();
});

test("data shows the cutoff, the contract and the training data", async ({ page }) => {
  await open(page, "/pipeline/data");
  await expect(page.getByTestId("headline")).toHaveText(/^Load measured up to \d\d:\d\d on \d+ \w{3}\.$/);
  await expect(page.getByTestId("cutoff")).toContainText("GridCast issues D");
  await expect(page.getByTestId("lineage")).toContainText("Azure ML data asset");
  await expect(page.getByTestId("training-data")).toContainText("feature set v2");
});

test("now names the largest source and the border balance", async ({ page }) => {
  await open(page, "/now");
  await expect(page.getByTestId("headline")).toHaveText(/ (is|was) Belgium's largest source of electricity at \d\d:\d\d/);
  await open(page, "/now/borders");
  await expect(page.getByTestId("headline")).toHaveText(/^Belgium is (importing|exporting) [\d,]+ MW on balance\.$/);
});

test("a stale snapshot says so", async ({ page }) => {
  await open(page, "/", new Date("2026-12-11T10:00:00Z"));
  await expect(badge(page)).toHaveText(/^Stale snapshot/);
  await expect(page.getByText(/^This snapshot is 3 days old/)).toBeVisible();
  await expect(page.getByTestId("headline")).toHaveText(/^In the last forecast, charge between/);
});

test("without our model the labels name Elia's forecast", async ({ page }) => {
  const elia = JSON.parse(readFileSync("public/data/forecasts/tomorrow-elia.json", "utf8"));
  await page.route("**/data/forecasts/tomorrow.json", (route) => route.fulfill({ json: { ...elia, degraded: true } }));
  await open(page, "/");
  await expect(badge(page)).toHaveText("Degraded");
  await expect(page.getByText("Showing Elia's day-ahead forecast — our model is unavailable.")).toBeVisible();
  await expect(page.getByTestId("foot-line")).toHaveText("Forecast: Elia day-ahead (our model unavailable).");
  await expect(page.getByRole("heading", { name: "Elia day-ahead forecast" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Compare with Elia/ })).toHaveCount(0);
});
