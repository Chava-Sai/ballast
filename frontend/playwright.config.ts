import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests in a real browser. Uses the locally installed Google Chrome
 * (channel "chrome"), so no browser download is needed. Locally, already-running
 * dev servers are reused; in CI both servers are started in simulated (offline) mode.
 */
const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3000";
const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "desktop-chrome",
      use: {
        ...devices["Desktop Chrome"],
        channel: "chrome",
        viewport: { width: 1440, height: 900 },
        // software WebGL in headless CI so the 3D board is exercised, not skipped
        launchOptions: { args: ["--enable-unsafe-swiftshader", "--use-angle=swiftshader"] },
      },
    },
  ],
  webServer: [
    {
      command:
        "cd ../backend && BALLAST_LLM_MODE=mock BALLAST_DATABASE_URL=sqlite+aiosqlite:///var/e2e/ballast.db " +
        "BALLAST_QDRANT_PATH=var/e2e/qdrant BALLAST_LOG_JSON=false uv run uvicorn app.main:app --port 8000",
      url: `${API_URL}/readyz`,
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
    },
    {
      command: "npm run dev -- --port 3000",
      url: BASE_URL,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
