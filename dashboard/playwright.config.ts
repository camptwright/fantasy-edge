import { defineConfig, devices } from "@playwright/test";

// The real API (on the empty, migrated test database) and the production build of the dashboard.
// Postgres and Redis come from the environment: CI services, or e2e/run-in-docker.sh locally.
const token = "e2e-only-token";

export default defineConfig({
  testDir: "e2e",
  snapshotPathTemplate: "{testDir}/__screenshots__/{arg}-{projectName}{ext}",
  expect: { toHaveScreenshot: { maxDiffPixelRatio: 0.01 } },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: "http://127.0.0.1:3100" },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
  webServer: [
    {
      command: "cd .. && .venv/bin/uvicorn src.api.main:app --host 127.0.0.1 --port 8000",
      url: "http://127.0.0.1:8000/health",
      env: { FANTASY_API_TOKEN: token },
      timeout: 60_000,
    },
    {
      command: "npm run build && npx next start -H 127.0.0.1 -p 3100",
      url: "http://127.0.0.1:3100/board",
      // FANTASY_LOCAL_ONLY swaps the Cloudflare Access check for a localhost-only one
      env: { FANTASY_LOCAL_ONLY: "true", FANTASY_API_URL: "http://127.0.0.1:8000", FANTASY_API_TOKEN: token },
      timeout: 300_000,
    },
  ],
});
