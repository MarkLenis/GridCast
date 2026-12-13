import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";

// The sample snapshot is exported for this moment (see the web workflow).
const NOW = new Date("2026-12-08T10:00:00Z");
const PAGES = ["/", "/forecast", "/charging", "/quality", "/model", "/system", "/system/architecture", "/system/api", "/system/about"];
// The nav's badge comes first; the phone menu holds a second one.
const badge = (page: Page) => page.locator("[data-mode]").first();

async function open(page: Page, path: string, now = NOW) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => {
    // The API is off: the health check's 404 is expected, everything else is not.
    if (m.type() === "error" && !m.text().includes("404")) errors.push(m.text());
  });
  await page.clock.setFixedTime(now);
  await page.goto(path);
  await expect(badge(page)).toBeVisible();
  return errors;
}

for (const path of PAGES) {
  test(`${path} works from the snapshot alone`, async ({ page }) => {
    const errors = await open(page, path);
    await expect(badge(page)).toHaveText(/^Snapshot \d+ Dec \d\d:\d\d$/);
    await expect(page.getByTestId("foot-line")).toHaveText("Forecast by GridCast model v2 (LightGBM, trained in Azure ML).");
    await expect(page.locator("main .footer")).toContainText("Not affiliated with or endorsed by Elia.");
    await expect(page.getByText("Loading…")).toHaveCount(0);
    // Nothing runs off the side of a phone.
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    expect(errors).toEqual([]);
  });
}

test("home names tomorrow's charging window and follows the session length", async ({ page }) => {
  await open(page, "/");
  const headline = page.getByTestId("headline");
  await expect(headline).toHaveText(/^Tomorrow, charge between \d\d:\d\d and \d\d:\d\d\.$/);
  const three = await headline.textContent();
  await page.getByRole("button", { name: "6 h", exact: true }).click();
  await expect(headline).not.toHaveText(three ?? "");
  const status = page.getByTestId("status-bar");
  await expect(status).toContainText(/days? without manual intervention · charging window hit on \d+ of the last 14 days/);
  for (const [name, href] of [["At home", "/charging"], ["Curious", "/forecast"], ["Data", "/system/api"]])
    await expect(page.getByRole("link", { name: new RegExp(`^${name}`) })).toHaveAttribute("href", href);
});

test("forecast ranges show backtest and live days", async ({ page }) => {
  await open(page, "/forecast");
  for (const range of ["1 d", "3 d", "7 d", "30 d", "90 d", "All"]) {
    await page.getByRole("button", { name: range, exact: true }).click();
    await expect(page.getByTestId("strip-note")).toBeVisible();
  }
  await expect(page.getByTestId("strip-note")).toHaveText(/^Live: mean \d+ MW over 26 days\. Backtest: \d+ MW over \d+ days$/);
  await expect(page.getByText("Since ", { exact: false }).first()).toBeVisible();
});

test("charging links the snapshot file the API answer comes from", async ({ page, request }) => {
  await open(page, "/charging");
  await page.getByRole("button", { name: "2 h", exact: true }).click();
  await expect(page.getByTestId("api-snippet")).toContainText('"hours": 2');
  await expect(page.getByTestId("api-curl")).toHaveText(/\/api\/v1\/charging-windows\/tomorrow\?hours=2&count=3"$/);
  await expect(page.getByText(/^Times are Brussels time \(UTC\+1\)\.$/)).toBeVisible();
  const link = page.getByRole("link", { name: "/data/charging-windows/tomorrow-2h.json" });
  const file = await request.get((await link.getAttribute("href")) ?? "");
  expect(file.ok()).toBe(true);
  expect((await file.json()).hours).toBe(2);
  await expect(page.getByTestId("best-window")).toHaveCount(3);
});

test("quality says how many days are backtest", async ({ page }) => {
  await open(page, "/quality");
  await expect(page.getByTestId("headline")).toHaveText(/^Mean error \d+ MW over the last 28 days\.$/);
  await expect(page.getByTestId("period-note")).toHaveText(/^Includes \d+ backtest days? from before 12 Nov/);
  await expect(page.getByText(/^Elia's week-ahead forecast, the one available when ours is issued: \d+ MW/)).toBeVisible();
  await page.getByRole("button", { name: "All", exact: true }).click();
  await expect(page.getByTestId("headline")).toHaveText(/over \d+ days\.$/);
});

test("the API page shows a sample answer for each route", async ({ page }) => {
  await open(page, "/system/api");
  await expect(page.getByTestId("api-sample")).toContainText('"intervals": [');
  await expect(page.getByTestId("api-sample")).toContainText("… 95 more");
  await page.getByRole("tab", { name: "/v1/decisions" }).click();
  await expect(page.getByTestId("api-path")).toHaveText("GET /v1/decisions");
  await expect(page.getByTestId("api-sample")).toContainText('"decisions": [');
  await page.getByRole("tab", { name: "/v1/metrics/summary" }).click();
  await expect(page.getByTestId("api-sample")).toContainText("the snapshot does not hold this route");
});

test("the model page compares every version on the backtest", async ({ page }) => {
  await open(page, "/model");
  await expect(page.getByTestId("headline")).toHaveText("Model v2 is serving.");
  await expect(page.getByTestId("versions")).toContainText("v2 · champion");
  await expect(page.getByTestId("versions")).toContainText("v1.1 · passed the gate");
});

test("the phone menu lists every page", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "the menu is for phones");
  await open(page, "/");
  await page.getByLabel("Menu").click();
  await expect(page.getByRole("link", { name: "Architecture" })).toBeVisible();
  await page.getByRole("link", { name: "Architecture" }).click();
  await expect(page).toHaveURL(/\/system\/architecture$/);
});

test("system shows runs, decisions and the last promotion", async ({ page }) => {
  await open(page, "/system");
  await expect(page.getByTestId("headline")).toHaveText("22 days without manual intervention.");
  await expect(page.getByTestId("run-title")).toHaveText("daily · succeeded");
  await expect(page.getByTestId("decisions")).toContainText("Rejected at gate");
  await expect(page.getByText(/^Last promotion · 25 Nov/)).toBeVisible();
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
