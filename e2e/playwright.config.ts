import { defineConfig } from "@playwright/test";

// Local only: the app runs on the host against Postgres + Valkey from compose,
// mail goes to Mailpit, and Turnstile uses Cloudflare's published test keys.
const BASE = process.env.E2E_BASE_URL ?? "http://localhost:8100";

export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"]],
  webServer: {
    command: "./run-app.sh",
    url: `${BASE}/health/live`,
    reuseExistingServer: true,
    timeout: 120_000,
  },
  use: { baseURL: BASE, trace: "off" },
});
