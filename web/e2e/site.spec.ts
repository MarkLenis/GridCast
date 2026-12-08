import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";

// The sample snapshot is exported for this moment (see the web workflow).
const NOW = new Date("2026-12-08T10:00:00Z");
const PAGES = ["/", "/forecast", "/charging", "/quality", "/model", "/system"];

async function open(page: Page, path: string, now = NOW) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => {
    // The API is off: the health check's 404 is expected, everything else is not.
    if (m.type() === "error" && !m.text().includes("404")) errors.push(m.text());
  });
  await page.clock.setFixedTime(now);
  await page.goto(path);
  await expect(page.locator("[data-mode]")).toBeVisible();
  return errors;
}

for (const path of PAGES) {
  test(`${path} works from the snapshot alone`, async ({ page }) => {
    const errors = await open(page, path);
    await expect(page.locator("[data-mode]")).toHaveText(/^Snapshot \d+ Dec \d\d:\d\d$/);
    await expect(page.getByTestId("foot-line")).toHaveText("Forecast by GridCast model v2 (LightGBM, trained in Azure ML).");
    await expect(page.getByText("Not affiliated with or endorsed by Elia.")).toBeVisible();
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
  await expect(page.getByText(/overlapped the actual best window on \d+ of the last 14 days/)).toBeVisible();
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
  await page.getByRole("button", { name: "All", exact: true }).click();
  await expect(page.getByTestId("headline")).toHaveText(/over \d+ days\.$/);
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
  await expect(page.locator("[data-mode]")).toHaveText(/^Stale snapshot/);
  await expect(page.getByText(/^This snapshot is 3 days old/)).toBeVisible();
  await expect(page.getByTestId("headline")).toHaveText(/^In the last forecast, charge between/);
});

test("without our model the labels name Elia's forecast", async ({ page }) => {
  const elia = JSON.parse(readFileSync("public/data/forecasts/tomorrow-elia.json", "utf8"));
  await page.route("**/data/forecasts/tomorrow.json", (route) => route.fulfill({ json: { ...elia, degraded: true } }));
  await open(page, "/");
  await expect(page.locator("[data-mode]")).toHaveText("Degraded");
  await expect(page.getByText("Showing Elia's day-ahead forecast — our model is unavailable.")).toBeVisible();
  await expect(page.getByTestId("foot-line")).toHaveText("Forecast: Elia day-ahead (our model unavailable).");
  await expect(page.getByRole("heading", { name: "Elia day-ahead forecast" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Compare with Elia/ })).toHaveCount(0);
});
