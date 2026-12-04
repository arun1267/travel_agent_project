import { defineConfig } from "@playwright/test";

import { tmpdir } from "node:os";
import { join } from "node:path";

const live = process.env.PLAYWRIGHT_LIVE_API === "1";
export default defineConfig({
  outputDir: join(tmpdir(), "travelbuddy-playwright-results"),
  testDir: "./e2e",
  use: { channel: "chromium", baseURL: "http://127.0.0.1:4173" },
  webServer: {
    command: "npm run build && npm run preview -- --host 127.0.0.1 --port 4173 --strictPort",
    url: "http://127.0.0.1:4173",
    env: { VITE_API_BASE_URL: live ? "http://127.0.0.1:8000" : "/" },
  },
});
