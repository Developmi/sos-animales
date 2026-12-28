import { defineConfig } from "@playwright/test";

// Read-only smoke checks against a deployed server. No database, no Docker, no writes:
// it only issues GET requests, so it is safe to point at production.
//
//   E2E_BASE_URL=https://example.org E2E_MEDIA_ORIGIN=https://media.example.org \
//     pnpm exec playwright test -c playwright.staging.config.ts
const BASE = process.env.E2E_BASE_URL;
if (!BASE) throw new Error("E2E_BASE_URL is required (the deployed site, https)");

export default defineConfig({
  testDir: "./staging",
  testIgnore: /prod-readonly\.spec\.ts/,
  fullyParallel: false,
  workers: 1,
  retries: 1,
  timeout: 30_000,
  reporter: [["list"]],
  use: { baseURL: BASE, trace: "off" },
});
