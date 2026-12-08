import { afterEach, describe, expect, it, vi } from "vitest";
import { get, mode, paths, resetData, snapshotUrl } from "../src/lib/data";

const INDEX = { "/v1/status": "status.json", [paths.windows(3)]: "charging-windows/tomorrow-3h.json" };

function serve(routes: Record<string, unknown>) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      calls.push(url);
      if (!(url in routes)) return new Response("{}", { status: url.startsWith("/api") ? 503 : 404 });
      return new Response(JSON.stringify(routes[url]), { status: 200 });
    }),
  );
  return calls;
}

afterEach(() => {
  resetData();
  vi.unstubAllGlobals();
});

describe("data layer", () => {
  it("falls back to the snapshot while the API is off", async () => {
    const calls = serve({ "/data/index.json": INDEX, "/data/status.json": { today: "2026-12-08" } });
    expect(await mode()).toBe("snapshot");
    expect(await get<{ today: string }>("/v1/status")).toEqual({ today: "2026-12-08" });
    expect(calls).not.toContain("/api/v1/status");
    expect(await snapshotUrl(paths.windows(3))).toBe("/data/charging-windows/tomorrow-3h.json");
  });

  it("reads the live API through the proxy when it is healthy", async () => {
    const calls = serve({ "/api/healthz": { status: "ok" }, "/api/v1/status": { today: "live" } });
    expect(await mode()).toBe("live");
    expect(await get("/v1/status")).toEqual({ today: "live" });
    await get("/v1/status"); // cached per page
    expect(calls.filter((c) => c === "/api/v1/status")).toHaveLength(1);
  });

  it("uses the snapshot when the API fails after the health check", async () => {
    serve({ "/api/healthz": { status: "ok" }, "/data/index.json": INDEX, "/data/status.json": { today: "snap" } });
    expect(await get("/v1/status")).toEqual({ today: "snap" });
  });

  it("rejects a request the snapshot does not hold", async () => {
    serve({ "/data/index.json": INDEX });
    await expect(get("/v1/history?days=2&resolution=hour")).rejects.toThrow(/not in the snapshot/);
  });

  it("asks for the requests the export writes", () => {
    expect(paths.history(null, "day")).toBe("/v1/history?resolution=day");
    expect(paths.history(7, "15min")).toBe("/v1/history?days=7&resolution=15min");
    expect(paths.windows(2)).toBe("/v1/charging-windows/tomorrow?hours=2&count=3");
  });
});
