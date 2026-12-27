import { test, expect, request as pwRequest, APIRequestContext, Page } from "@playwright/test";
import {
  BASE, DUMMY_TURNSTILE, adminSession, animalIdByName, clearLimits, createAnimal, createCampaign, freshIp,
  linkIn, mailsTo, originHeader, panelLogin, postForm, registerOrg, resetState, sourceIdByEmail, sql,
  verifiedOrg, waitForMail, confirmOrgEmail, ADMIN_PASSWORD,
} from "../helpers";

const XSS_ORG = `Ñandú <script>window.__pwn=1</script>`;
const XSS_ANIMAL = `<img src=x onerror="window.__pwn=1">Rex`;
const XSS_NOTE = `<svg onload="window.__pwn=1"> nota`;
const ORG = { name: XSS_ORG, email: "xss@sos-e2e.com" };
let org: APIRequestContext, visitor: APIRequestContext, admin: APIRequestContext;
let orgId = 0, animalId = 0, campaignId = 0;
const ctx = (ip = freshIp()) => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": ip } });

test.beforeAll(async () => {
  await resetState();
  [org, visitor, admin] = [await ctx(), await ctx(), await ctx()];
  await adminSession(admin);
  orgId = await verifiedOrg(visitor, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: XSS_ANIMAL, description: `<script>window.__pwn=1</script> ${XSS_NOTE}`, breed: `<b onmouseover="window.__pwn=1">x</b>` });
  animalId = Number(sql("SELECT max(id) FROM animal_profiles"));
  await createCampaign(org, { title: "Jornada <script>window.__pwn=1</script>", requirements: XSS_NOTE });
  campaignId = Number(sql("SELECT max(id) FROM campaigns"));
  const reporter = await ctx();
  await postForm(reporter, "/community/update", { update_type: "wrong_info", note: XSS_NOTE, animal_id: String(animalId), accept_terms: "true" });
  await reporter.dispose();
});
test.afterAll(async () => { for (const c of [org, visitor, admin]) await c.dispose(); });
test.beforeEach(() => clearLimits());

const RAW = [/<script>window\.__pwn/, /<img src=x onerror/, /<svg onload/, /<b onmouseover/];

test("XSS payloads in organization, animal, campaign and report note are escaped in the HTML", async () => {
  const pages: [string, APIRequestContext][] = [
    ["/sources", visitor], [`/sources/${orgId}`, visitor], ["/animals/list", visitor], [`/animals/${animalId}`, visitor],
    [`/sterilization/campaigns/${campaignId}`, visitor], [`/community/list?animal_id=${animalId}`, visitor],
    ["/sterilization/campaigns", visitor], ["/panel", org], [`/panel/animales/${animalId}`, org],
    ["/admin/sources", admin], ["/admin/comentarios", admin], ["/admin/animals", admin], [`/admin/animals/${animalId}/edit`, admin],
    [`/admin/sources/${orgId}/edit`, admin], ["/admin/sterilizations", admin],
  ];
  for (const [path, who] of pages) {
    const res = await who.get(path);
    expect(res.status(), path).toBe(200);
    const html = await res.text();
    for (const re of RAW) expect(html, `${path} leaks ${re}`).not.toMatch(re);
  }
});

async function noScriptRuns(page: Page, path: string) {
  const dialogs: string[] = [];
  page.on("dialog", (d) => { dialogs.push(d.message()); void d.dismiss(); });
  await page.goto(path);
  await page.waitForLoadState("load");
  await page.waitForTimeout(600);
  expect(await page.evaluate(() => (window as unknown as { __pwn?: number }).__pwn), path).toBeUndefined();
  expect(dialogs).toEqual([]);
}

test("browser: no payload executes on public pages, including HTMX fragments", async ({ page }) => {
  await page.context().setExtraHTTPHeaders({ "x-forwarded-for": freshIp() });
  for (const p of ["/sources", `/sources/${orgId}`, "/animals/", `/animals/${animalId}`, `/sterilization/campaigns/${campaignId}`]) {
    await noScriptRuns(page, p);
  }
});

test("browser: no payload executes in the panel or in the admin", async ({ browser }) => {
  const c1 = await browser.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  const jar = await org.storageState();
  await c1.addCookies(jar.cookies);
  await noScriptRuns(await c1.newPage(), "/panel");
  await c1.close();
  const c2 = await browser.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  await c2.addCookies((await admin.storageState()).cookies);
  const p = await c2.newPage();
  for (const path of ["/admin/sources", "/admin/animals"]) await noScriptRuns(p, path);
  await c2.close();
});

test("mails escape the organization name and the admin's rejection reason", async () => {
  const bad = { name: `<b>Negrita</b> "Org"`, email: "negrita@sos-e2e.com" };
  const v = await ctx();
  await registerOrg(v, bad);
  await confirmOrgEmail(v, bad.email);
  const id = sourceIdByEmail(bad.email);
  await admin.post(`/admin/sources/${id}/reject`, { form: { reason: `<script>window.__pwn=1</script> motivo` }, headers: originHeader, maxRedirects: 0 });
  const mail = await waitForMail(bad.email, /Sobre el registro/);
  const full = await (await fetch(`http://127.0.0.1:8025/api/v1/message/${mail.ID}`)).json();
  expect(full.HTML).not.toMatch(/<script>window\.__pwn/);
  expect(full.HTML).not.toContain("<b>Negrita</b>");
  const pending = await waitForMail("admin@sos-e2e.com", /por validar/);
  const adminMail = await (await fetch(`http://127.0.0.1:8025/api/v1/message/${pending.ID}`)).json();
  expect(adminMail.HTML).not.toContain("<b>Negrita</b>");
  await v.dispose();
});

test("a link works only for its own purpose, and every GET leaves state untouched", async () => {
  const v = await ctx();
  const mails = await mailsTo(ORG.email);
  const confirm = linkIn(mails.find((m) => /Confirma/.test(m.Subject))!, "sources/confirm");
  // a confirmation token does not open the panel, nor a report review
  expect((await v.get(`/panel/entrar/${confirm.token}`)).status()).toBe(410);
  expect((await v.get(`/reportes/${confirm.token}`)).status()).toBe(410);
  expect((await v.post(`/panel/entrar/${confirm.token}`, { headers: originHeader })).status()).toBe(410);
  const before = sql("SELECT count(*) || '|' || coalesce(sum(CASE WHEN used_at IS NULL THEN 0 ELSE 1 END),0) FROM signed_tokens");
  for (const p of ["/panel/salir", "/panel/animales/1/retirar", "/community/1/vote", "/admin/maintenance/toggle"]) {
    expect([405, 404, 302, 401]).toContain((await v.get(p, { maxRedirects: 0 })).status());
  }
  expect(sql("SELECT count(*) || '|' || coalesce(sum(CASE WHEN used_at IS NULL THEN 0 ELSE 1 END),0) FROM signed_tokens")).toBe(before);
  await v.dispose();
});

test("rate limit: registration is limited per network", async () => {
  const v = await ctx("10.77.7.7");
  const codes: number[] = [];
  for (let i = 0; i < 12; i++) {
    codes.push((await registerOrg(v, { name: `Limite ${i} Fundación`, email: `limite${i}@sos-e2e.com` })).status());
  }
  expect(codes.slice(0, 10).every((c) => c === 200)).toBe(true);
  expect(codes.slice(10)).toEqual([429, 429]);
  await v.dispose();
});

test("rate limit: admin login allows 5 attempts a minute", async () => {
  const v = await ctx("10.88.8.8");
  const codes: number[] = [];
  for (let i = 0; i < 7; i++) codes.push((await v.post("/auth/login", { form: { password: "mal" }, maxRedirects: 0 })).status());
  expect(codes.slice(0, 5)).toEqual([400, 400, 400, 400, 400]);
  expect(codes.slice(5)).toEqual([429, 429]);
  // even the right password is refused while limited
  expect((await v.post("/auth/login", { form: { password: ADMIN_PASSWORD }, maxRedirects: 0 })).status()).toBe(429);
  await v.dispose();
});

test("rate limit: panel access is limited per network", async () => {
  const v = await ctx("10.99.9.9");
  const codes: number[] = [];
  for (let i = 0; i < 12; i++) codes.push((await postForm(v, "/panel/acceso", { email: `otro${i}@sos-e2e.com` }, originHeader)).status());
  expect(codes.slice(0, 10).every((c) => c === 200)).toBe(true);
  expect(codes.slice(10)).toEqual([429, 429]);
  await v.dispose();
});

test("Turnstile: Cloudflare test token is accepted by the form", async () => {
  // A refused token needs the always-fail secret, which is set per app start, not per request
  const v = await ctx();
  const res = await v.post("/sources/register", {
    form: { name: "Sin Token Org", type: "community", municipality: "Medellín", department: "Antioquia", contact_email: "tok@sos-e2e.com", accept_terms: "true", "cf-turnstile-response": DUMMY_TURNSTILE },
  });
  expect(res.status()).toBe(200);
  await v.dispose();
});

test("every admin POST refuses a foreign or missing Origin, even with a valid admin cookie", async () => {
  const id = sourceIdByEmail(ORG.email);
  const before = (await mailsTo(ORG.email)).length;
  for (const headers of [{ origin: "https://evil.example" }, { origin: "null" }, {}]) {
    const res = await admin.post(`/admin/sources/${id}/access-link`, { headers, maxRedirects: 0 });
    expect(res.status()).toBe(403);
  }
  expect(await mailsTo(ORG.email)).toHaveLength(before); // refused requests sent nothing
  const ok = await admin.post(`/admin/sources/${id}/access-link`, { headers: originHeader, maxRedirects: 0 });
  expect(ok.status()).toBe(303);
});
