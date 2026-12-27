import { execFileSync } from "node:child_process";
import { APIRequestContext } from "@playwright/test";
import { test, expect } from "./fixtures";
import {
  adminSession, animalIdByName, apiContext, clearLimits, createAnimal, freshIp, housekeeping, mailsTo, panelLogin,
  postForm, resetState, sql, verifiedOrg, waitForMail,
} from "../helpers";

const NET = "sos_prodlike_net";
const docker = (...a: string[]) => execFileSync("docker", a, { stdio: "ignore" });
/** Put a container back on the network under its service name (a bare `network connect` loses the alias). */
const reconnect = (container: string, alias: string) => docker("network", "connect", "--alias", alias, NET, container);
const ORG = { name: "Resiliencia", email: "resiliencia@sos-e2e.com" };
let org: APIRequestContext;
let visitor: APIRequestContext;

/** Wait until the public site answers again after an outage. */
async function recovered(ms = 40_000): Promise<number> {
  const start = Date.now();
  while (Date.now() - start < ms) {
    const res = await visitor.get("/animals/list").catch(() => undefined);
    if (res?.status() === 200) return Date.now() - start;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("the site did not recover");
}

test.beforeAll(async () => {
  await resetState();
  visitor = await apiContext();
  const admin = await apiContext();
  await adminSession(admin);
  org = await apiContext();
  await verifiedOrg(visitor, admin, ORG);
  await panelLogin(org, ORG.email);
  expect((await createAnimal(org, { name: "Persistente" })).status()).toBe(303);
  await admin.dispose();
  clearLimits();
});
test.afterAll(async () => {
  for (const [c, alias] of [["sos_prodlike_s3", "s3"], ["sos_prodlike_db", "db"]]) { try { reconnect(c, alias); } catch { /* already connected */ } }
  for (const c of ["sos_prodlike_valkey", "sos_prodlike_mailpit"]) { try { docker("start", c); } catch { /* running */ } }
  await org.dispose(); await visitor.dispose();
});

test("object storage unreachable: uploads fail cleanly without a half-created animal; browsing keeps working; recovery needs no restart", async () => {
  docker("network", "disconnect", NET, "sos_prodlike_s3");
  try {
    const started = Date.now();
    const res = await createAnimal(org, { name: "SinAlmacen" });
    const elapsed = Date.now() - started;
    test.info().annotations.push({ type: "observed", description: `upload with storage down: HTTP ${res.status()} in ${elapsed} ms` });
    expect(res.status()).toBe(503);
    expect(await res.text()).toContain("No fue posible guardar las fotos");
    expect(elapsed).toBeLessThan(30_000);
    expect(sql("SELECT count(*) FROM animal_profiles WHERE name='SinAlmacen'")).toBe("0");
    expect((await visitor.get("/")).status()).toBe(200);
    expect((await visitor.get("/animals/list")).status()).toBe(200);
  } finally {
    reconnect("sos_prodlike_s3", "s3");
  }
  await new Promise((r) => setTimeout(r, 1500));
  expect((await createAnimal(org, { name: "ConAlmacen" })).status()).toBe(303);
});

test("cache down: the site still answers; limits and sessions degrade without errors; recovery needs no restart", async () => {
  docker("stop", "sos_prodlike_valkey");
  try {
    const started = Date.now();
    const home = await visitor.get("/");
    test.info().annotations.push({ type: "observed", description: `home with cache down: HTTP ${home.status()} in ${Date.now() - started} ms` });
    expect(home.status()).toBe(200);
    expect((await visitor.get("/animals/list")).status()).toBe(200);
    const vote = await postForm(visitor, "/community/999/vote", {});
    test.info().annotations.push({ type: "observed", description: `vote with cache down: HTTP ${vote.status()}` });
    expect(vote.status()).toBeLessThan(500);
    const live = await visitor.get("/health/live");
    expect(live.status()).toBe(200);
    const ready = await visitor.get("/health/ready");
    test.info().annotations.push({ type: "observed", description: `/health/ready with cache down: HTTP ${ready.status()}` });
  } finally {
    docker("start", "sos_prodlike_valkey");
  }
  const took = await recovered();
  test.info().annotations.push({ type: "observed", description: `cache recovery: ${took} ms` });
  expect((await visitor.get("/health/ready")).status()).toBe(200);
});

test("database unreachable: errors are 5xx without hanging, liveness stays up, readiness fails, and the pool recovers", async () => {
  docker("network", "disconnect", NET, "sos_prodlike_db");
  try {
    const started = Date.now();
    const res = await visitor.get("/animals/list", { timeout: 40_000 }).catch(() => undefined);
    const elapsed = Date.now() - started;
    test.info().annotations.push({ type: "observed", description: `public list with database down: HTTP ${res?.status()} in ${elapsed} ms` });
    expect(res, "the request must end, not hang").toBeDefined();
    expect(res!.status()).toBeGreaterThanOrEqual(500);
    expect(elapsed).toBeLessThan(35_000);
    expect((await visitor.get("/health/live")).status()).toBe(200);
    const ready = await visitor.get("/health/ready", { timeout: 40_000 });
    test.info().annotations.push({ type: "observed", description: `/health/ready with database down: HTTP ${ready.status()}` });
    expect(ready.status()).toBe(503);
  } finally {
    reconnect("sos_prodlike_db", "db");
  }
  const took = await recovered();
  test.info().annotations.push({ type: "observed", description: `database recovery: ${took} ms` });
  expect(sql("SELECT count(*) FROM animal_profiles WHERE name='Persistente'")).toBe("1");
});

test("mail provider down: a registration still answers; housekeeping exits 1, keeps the notice pending and succeeds once mail is back", async ({ page }) => {
  const anon = await apiContext();
  docker("stop", "sos_prodlike_mailpit");
  try {
    await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
    await page.goto("/sources/register");
    await page.fill('input[name="name"]', "Sin Correo");
    await page.selectOption("#source-type", "community");
    await page.selectOption("#source-dept", { label: "Antioquia" });
    await page.selectOption("#source-muni", { label: "Medellín" });
    await page.fill('input[name="contact_email"]', "sincorreo@sos-e2e.com");
    await page.check('input[name="accept_terms"]');
    await expect(page.locator('input[name="cf-turnstile-response"]')).toBeAttached();
    await page.getByRole("button", { name: /registr|enviar/i }).click();
    // the visitor is told; the row stays unconfirmed (and expired) so the same address can try again at once
    await expect(page.locator("main")).toContainText("No fue posible enviar el correo de confirmación", { timeout: 25_000 });
    expect(sql("SELECT status FROM sources WHERE contact_email='sincorreo@sos-e2e.com'")).toBe("unconfirmed");

    sql("UPDATE animal_profiles SET expires_at = now() + interval '3 days', renewal_notified_at = NULL WHERE name='Persistente'");
    const down = housekeeping();
    expect(down.code).toBe(1);
    expect(down.json.failed).toEqual(["animals_notified"]);
    expect(sql("SELECT renewal_notified_at IS NULL FROM animal_profiles WHERE name='Persistente'")).toBe("t");
  } finally {
    docker("start", "sos_prodlike_mailpit");
  }
  for (let i = 0; i < 30; i++) {
    if (await fetch("http://127.0.0.1:8025/api/v1/info").then((r) => r.ok).catch(() => false)) break;
    await new Promise((r) => setTimeout(r, 500));
  }
  const retry = await postForm(anon, "/sources/register", {
    name: "Sin Correo", type: "community", municipality: "Medellín", department: "Antioquia",
    contact_email: "sincorreo@sos-e2e.com", accept_terms: "true",
  });
  expect(retry.status()).toBe(200);
  await waitForMail("sincorreo@sos-e2e.com", /confirm/i);
  const dry = housekeeping(["--dry-run"]);
  expect(dry.code).toBe(0);
  const up = housekeeping();
  expect(up.code).toBe(0);
  expect(up.json).toMatchObject({ animals_notified: 1, failed: [] });
  const mail = await waitForMail(ORG.email, /vence pronto/);
  expect(mail.Text).toContain("https://sos.e2e.test/panel/renovar/");
  expect((await mailsTo(ORG.email)).filter((m) => /vence pronto/.test(m.Subject))).toHaveLength(1);
  expect(animalIdByName("Persistente")).toBeGreaterThan(0);
  await anon.dispose();
});
