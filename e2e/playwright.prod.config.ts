import { defineConfig } from "@playwright/test";

// Browser pass over a live site: GET only, no form is submitted, paced. Videos and traces go to
// E2E_OUT (default e2e/prod-results, ignored by git).
//   E2E_BASE_URL=https://example.org E2E_MEDIA_ORIGIN=https://media.example.org \
//     pnpm exec playwright test -c playwright.prod.config.ts
const BASE = process.env.E2E_BASE_URL;
if (!BASE) throw new Error("E2E_BASE_URL is required (the deployed site, https)");
const OUT = process.env.E2E_OUT ?? "./prod-results";

export default defineConfig({
  testDir: "./staging",
  testMatch: /prod-readonly\.spec\.ts/,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  outputDir: `${OUT}/results`,
  reporter: [["list"], ["json", { outputFile: `${OUT}/report.json` }]],
  use: {
    baseURL: BASE,
    headless: process.env.E2E_HEADED !== "1",
    video: "on",
    trace: "retain-on-failure",
  },
});
