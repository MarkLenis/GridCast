// @ts-check
import { defineConfig } from "astro/config";
import react from "@astrojs/react";

// Static build for Azure Static Web Apps; the proxy function lives in api/.
export default defineConfig({
  output: "static",
  trailingSlash: "never",
  build: { format: "file" },
  integrations: [react()],
});
