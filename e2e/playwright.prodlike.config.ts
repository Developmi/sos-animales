import { readFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { defineConfig } from "@playwright/test";

// Production-like run: the app image with APP_ENV=production behind TLS and the production proxy
// image, all in ephemeral containers (prodlike/up.sh). The browser resolves the test names itself;
// API clients reach the front by address and send the Host header (see helpers.apiContext).
const RUN = path.join(__dirname, "prodlike", ".run");
for (const line of readFileSync(path.join(RUN, "test.env"), "utf8").split("\n")) {
  if (line.includes("=")) process.env[line.slice(0, line.indexOf("="))] = line.slice(line.indexOf("=") + 1);
}
Object.assign(process.env, {
  E2E_BASE_URL: "https://127.0.0.1",
  E2E_PUBLIC_ORIGIN: "https://sos.e2e.test",
  E2E_HOST: "sos.e2e.test",
  E2E_IP_HEADER: "x-test-client-ip",
  E2E_TURNSTILE_TOKEN: "pass.api",
  E2E_DB_CONTAINER: "sos_prodlike_db",
  E2E_DB_NAME: "sos_animales",
  E2E_VALKEY_CONTAINER: "sos_prodlike_valkey",
  E2E_VALKEY_DB: "0",
  E2E_WEB_CONTAINER: "sos_prodlike_web",
  E2E_ENV_FILE: path.join(RUN, "web.env"),
});

// Videos and traces stay outside the repository
const OUT = process.env.E2E_OUT_DIR ?? path.join(os.homedir(), "auditorias", "sos-e2e-2026-12-27");
const headed = process.env.E2E_HEADED === "1";

export default defineConfig({
  testDir: "./prodlike",
  testMatch: "*.spec.ts",
  outputDir: path.join(OUT, "results"),
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  reporter: [["list"], ["json", { outputFile: path.join(OUT, "report.json") }]],
  use: {
    baseURL: "https://sos.e2e.test",
    ignoreHTTPSErrors: true,
    headless: !headed,
    video: "on",
    trace: "retain-on-failure",
    launchOptions: {
      slowMo: headed ? 150 : 0,
      args: ["--host-resolver-rules=MAP sos.e2e.test 127.0.0.1,MAP media.sos.e2e.test 127.0.0.1"],
    },
  },
});
