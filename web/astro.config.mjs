// @ts-check
import { defineConfig } from "astro/config";
import react from "@astrojs/react";

// Static build for Azure Static Web Apps; the proxy function lives in api/.
export default defineConfig({
  output: "static",
  trailingSlash: "never",
  build: { format: "file" },
  integrations: [react()],
  // Old addresses from the five-section site, and from before it.
  redirects: {
    "/tomorrow": "/",
    "/tomorrow/charging": "/",
    "/tomorrow/solar": "/",
    "/tomorrow/prices": "/",
    "/charging": "/",
    "/now": "/",
    "/now/borders": "/",
    "/forecast": "/",
    "/forecast/quality": "/quality",
    "/forecast/model": "/quality/model",
    "/model": "/quality/model",
    "/data": "/developers/downloads",
    "/system": "/pipeline",
    "/system/architecture": "/pipeline/architecture",
    "/system/api": "/developers",
    "/system/about": "/",
  },
});
