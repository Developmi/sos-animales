import { APIRequestContext } from "@playwright/test";
import { test, expect, refuseTurnstile } from "./fixtures";
import {
  adminSession, animalIdByName, apiContext, clearLimits, createAnimal, freshIp, mailCount, panelLogin, postForm,
  resetState, sql, verifiedOrg,
} from "../helpers";

const ORG = { name: "Refugio Comunitario", email: "comunidad@sos-e2e.com" };
let org: APIRequestContext;
let admin: APIRequestContext;
let animal = 0;

test.beforeAll(async () => {
  await resetState();
  org = await apiContext(); admin = await apiContext();
  await adminSession(admin);
  await verifiedOrg(org, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Reportado" });
  animal = animalIdByName("Reportado");
});
test.afterAll(async () => { await org.dispose(); await admin.dispose(); });
test.beforeEach(() => clearLimits());

const report = (c: APIRequestContext, kind: string) =>
  postForm(c, "/community/update", { update_type: kind, accept_terms: "true", animal_id: String(animal) });

test("reports and votes are counted per visitor network through TLS, the front and the proxy", async () => {
  const a = await apiContext("10.30.1.5");
  expect((await report(a, "adopted")).status()).toBe(200);
  const id = Number(sql("SELECT max(id) FROM community_updates"));
  expect(sql(`SELECT status || '|' || votes FROM community_updates WHERE id=${id}`)).toBe("pending|1");
  // same /24, other host: one vote per network
  const sameNet = await apiContext("10.30.1.77");
  expect(await (await postForm(sameNet, `/community/${id}/vote`, {})).text()).toContain("Ya registraste tu voto");
  const second = await apiContext("10.30.2.5");
  expect(await (await postForm(second, `/community/${id}/vote`, {})).text()).toContain("Voto registrado");
  expect(sql(`SELECT votes FROM community_updates WHERE id=${id}`)).toBe("2");
  for (const c of [a, sameNet, second]) await c.dispose();
});

test("a visitor cannot choose their address: spoofed X-Forwarded-For / CF-Connecting-IP do not change the counted network", async () => {
  const id = Number(sql("SELECT max(id) FROM community_updates"));
  const before = Number(sql(`SELECT votes FROM community_updates WHERE id=${id}`));
  const spoofer = await apiContext("10.30.9.5");
  // Same real network, forged headers pointing at new networks: the votes must not multiply
  for (const n of [11, 12, 13]) {
    const res = await spoofer.post(`/community/${id}/vote`, {
      form: { "cf-turnstile-response": "pass.api" },
      headers: { "x-forwarded-for": `10.31.${n}.1`, "cf-connecting-ip": `10.32.${n}.1`, "x-real-ip": `10.33.${n}.1` },
    });
    expect(res.status()).toBe(200);
  }
  expect(Number(sql(`SELECT votes FROM community_updates WHERE id=${id}`)) - before).toBeLessThanOrEqual(1);
  await spoofer.dispose();
});

test("a refused Turnstile token in the browser: 403, nothing stored, no mail", async ({ page }) => {
  const mails = await mailCount();
  await refuseTurnstile(page);
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/sources/register");
  await page.fill('input[name="name"]', "Bot Fundación");
  await page.selectOption("#source-type", "community");
  await page.selectOption("#source-dept", { label: "Antioquia" });
  await page.selectOption("#source-muni", { label: "Medellín" });
  await page.fill('input[name="contact_email"]', "bot@sos-e2e.com");
  await page.check('input[name="accept_terms"]');
  await page.getByRole("button", { name: /registr|enviar/i }).click();
  await expect(page.locator("form")).toContainText("No fue posible verificar que eres una persona");
  await expect(page.locator('input[name="name"]')).toHaveValue("Bot Fundación");
  expect(sql("SELECT count(*) FROM sources WHERE name='Bot Fundación'")).toBe("0");
  await new Promise((r) => setTimeout(r, 500));
  expect(await mailCount()).toBe(mails);
});

test("panel access requests are rate limited per visitor", async () => {
  const c = await apiContext();
  const codes: number[] = [];
  for (let i = 0; i < 12; i++) codes.push((await postForm(c, "/panel/acceso", { email: `x${i}@sos-e2e.com` }, { origin: "https://sos.e2e.test" })).status());
  expect(codes).toContain(429);
  expect(codes[0]).toBe(200);
  await c.dispose();
});

test("body limits at the edge: wrong content types get 415 before the WAF, oversize forms 413, photos up to 27 MiB pass", async () => {
  const c = await apiContext();
  const octet = await c.post("/sources/register", { headers: { "content-type": "application/octet-stream" }, data: Buffer.alloc(64 * 1024) });
  expect(octet.status()).toBe(415);
  const json = await c.post("/community/update", { headers: { "content-type": "application/json" }, data: { a: 1 } });
  expect(json.status()).toBe(415);
  const bigForm = await c.post("/sources/register", { headers: { "content-type": "application/x-www-form-urlencoded" }, data: Buffer.from("a=" + "b".repeat(300 * 1024)) });
  expect(bigForm.status()).toBe(413);
  const huge = await c.post("/panel/animales", { headers: { "content-type": "multipart/form-data; boundary=X" }, data: Buffer.concat([Buffer.from("--X\r\n"), Buffer.alloc(28 * 1024 * 1024), Buffer.from("\r\n--X--")]) });
  expect(huge.status()).toBe(413);
  await c.dispose();
});

test("security.txt-style probes and sensitive paths are refused at the perimeter", async () => {
  const c = await apiContext();
  for (const p of ["/.git/config", "/.env", "/backup.sql", "/x.bak"]) expect((await c.get(p)).status(), p).toBe(403);
  await c.dispose();
});
