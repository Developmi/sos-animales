import { spawn, ChildProcess } from "node:child_process";
import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import { DUMMY_TURNSTILE, ROOT, appEnv, clearLimits, freshIp, mailCount, resetState, sql } from "../helpers";

// A second app instance whose Turnstile secret is Cloudflare's official "always fails" test key.
const PORT = 8101;
const URL = `http://localhost:${PORT}`;
const ALWAYS_FAILS = "2x0000000000000000000000000000000AA";
let server: ChildProcess;
let client: APIRequestContext;
let cloudflareReachable = true;

test.beforeAll(async () => {
  test.setTimeout(120_000);
  cloudflareReachable = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", { method: "POST", body: new URLSearchParams({ secret: ALWAYS_FAILS, response: "x" }) })
    .then((r) => r.ok).catch(() => false);
  await resetState();
  server = spawn("uv", ["run", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(PORT)], {
    cwd: ROOT,
    env: { ...process.env, ...appEnv, BASE_URL: URL, TURNSTILE_SECRET_KEY: ALWAYS_FAILS },
    stdio: "ignore",
  });
  for (let i = 0; i < 60; i++) {
    if (await fetch(`${URL}/health/live`).then((r) => r.ok).catch(() => false)) break;
    await new Promise((r) => setTimeout(r, 1000));
  }
  client = await pwRequest.newContext({ baseURL: URL, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
});
test.afterAll(async () => {
  await client?.dispose();
  server?.kill("SIGTERM");
});
test.beforeEach(() => { test.skip(!cloudflareReachable, "Cloudflare siteverify is unreachable from this machine"); clearLimits(); });

const form = (extra: Record<string, string>) => ({ "cf-turnstile-response": DUMMY_TURNSTILE, ...extra });

test("registration with a refused Turnstile token: 403, nothing stored, no mail", async () => {
  const mails = await mailCount();
  const res = await client.post("/sources/register", {
    form: form({ name: "Bot Fundación", type: "community", municipality: "Medellín", department: "Antioquia", contact_email: "bot@sos-e2e.com", accept_terms: "true" }),
  });
  expect(res.status()).toBe(403);
  expect(await res.text()).toContain("No fue posible verificar que eres una persona");
  expect(sql("SELECT count(*) FROM sources WHERE name='Bot Fundación'")).toBe("0");
  await new Promise((r) => setTimeout(r, 500));
  expect(await mailCount()).toBe(mails);
});

test("panel access, reports and votes are refused too", async () => {
  const access = await client.post("/panel/acceso", { form: form({ email: "x@sos-e2e.com" }), headers: { origin: URL } });
  expect(access.status()).toBe(403);
  const report = await client.post("/community/update", { form: form({ update_type: "full", campaign_id: "1", accept_terms: "true" }) });
  expect(report.status()).toBe(403);
  const vote = await client.post("/community/1/vote", { form: form({}) });
  expect(vote.status()).toBe(403);
  expect(sql("SELECT count(*) FROM community_updates")).toBe("0");
});

test("a refused token is refused every time, not cached as good", async () => {
  for (let i = 0; i < 3; i++) {
    const res = await client.post("/community/1/vote", { form: form({}) });
    expect(res.status()).toBe(403);
  }
});

test("in development an absent token is let through (documented lenient mode); a refused one never is", async () => {
  const missing = await client.post("/community/1/vote", { form: {} });
  expect(missing.status()).toBe(404); // got past Turnstile, the report just does not exist
});
