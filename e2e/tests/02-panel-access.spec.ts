import { createHmac } from "node:crypto";
import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  BASE, adminSession, clearLimits, appEnv, freshIp, linkIn, mailCount, mailsTo, originHeader, panelLogin,
  postForm, registerOrg, confirmOrgEmail, resetState, sourceIdByEmail, sql, verifiedOrg, waitForMail,
} from "../helpers";

let admin: APIRequestContext;
const ctx = () => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
const ORG = { name: "Patitas Felices", email: "patitas@sos-e2e.com" };
let orgId = 0;

function forgedCookie(sourceId: number, expiresInSeconds: number, secret = appEnv.SECRET_KEY, version = 0) {
  const expires = Math.floor(Date.now() / 1000) + expiresInSeconds;
  const sig = createHmac("sha256", secret).update(`panel:${sourceId}:${version}:${expires}`).digest("hex");
  return `${sourceId}.${version}.${expires}.${sig}`;
}

test.beforeAll(async () => {
  await resetState();
  admin = await ctx();
  await adminSession(admin);
  const visitor = await ctx();
  orgId = await verifiedOrg(visitor, admin, ORG);
  await visitor.dispose();
});
test.afterAll(async () => { await admin.dispose(); });
test.beforeEach(() => clearLimits());

test("the same answer for an existing and an unknown address; mail only for the real one", async () => {
  const a = await ctx();
  const before = await mailCount();
  const known = await postForm(a, "/panel/acceso", { email: ORG.email }, originHeader);
  const unknown = await postForm(a, "/panel/acceso", { email: "nadie@sos-e2e.com" }, originHeader);
  expect(known.status()).toBe(200);
  expect(unknown.status()).toBe(known.status());
  expect(await unknown.text()).toBe(await known.text());
  await waitForMail(ORG.email, /Enlace de acceso/);
  expect(await mailsTo("nadie@sos-e2e.com")).toHaveLength(0);
  expect(await mailCount()).toBe(before + 1);
  await a.dispose();
});

test("a pending organization gets no panel link", async () => {
  const a = await ctx();
  const pending = { name: "Aun Pendiente", email: "pendiente@sos-e2e.com" };
  await registerOrg(a, pending);
  await confirmOrgEmail(a, pending.email);
  const res = await postForm(a, "/panel/acceso", { email: pending.email }, originHeader);
  expect(res.status()).toBe(200);
  await new Promise((r) => setTimeout(r, 1000));
  expect((await mailsTo(pending.email)).filter((m) => /Enlace de acceso/.test(m.Subject))).toHaveLength(0);
  await a.dispose();
});

test("magic link: GET does not spend it, POST logs in once, 2 h session cookie", async () => {
  const a = await ctx();
  await postForm(a, "/panel/acceso", { email: ORG.email }, originHeader);
  const mails = (await mailsTo(ORG.email)).filter((m) => /Enlace de acceso/.test(m.Subject));
  const { path } = linkIn(mails[0], "panel/entrar");
  expect((await a.get(path)).status()).toBe(200);
  expect((await a.get(path)).status()).toBe(200);
  const enter = await a.post(path, { headers: originHeader, maxRedirects: 0 });
  expect(enter.status()).toBe(303);
  expect(enter.headers()["location"]).toBe("/panel");
  const cookie = enter.headersArray().find((h) => h.name.toLowerCase() === "set-cookie")!.value;
  expect(cookie).toMatch(/sos_panel=/);
  expect(cookie).toMatch(/Max-Age=7200/i);
  expect(cookie).toMatch(/HttpOnly/i);
  expect(cookie).toMatch(/SameSite=strict/i);
  expect((await a.get("/panel")).status()).toBe(200);
  // single use: the same organization's session goes to the panel with a notice, nobody else gets in
  const again = await a.post(path, { headers: originHeader, maxRedirects: 0 });
  expect(again.status()).toBe(303);
  expect(again.headers()["location"]).toBe("/panel?aviso=ya-entraste");
  const stranger = await ctx();
  expect((await stranger.post(path, { headers: originHeader })).status()).toBe(410);
  const page = await stranger.get(path);
  expect(page.status()).toBe(410);
  expect(await page.text()).toContain("Pedir un enlace nuevo");
  await stranger.dispose();
  await a.dispose();
});

test("an expired or tampered link is refused (the expiry is signed into the token)", async () => {
  const a = await ctx();
  await postForm(a, "/panel/acceso", { email: ORG.email }, originHeader);
  const mails = (await mailsTo(ORG.email)).filter((m) => /Enlace de acceso/.test(m.Subject));
  const { token } = linkIn(mails[0], "panel/entrar");
  const [jti, , ] = token.split(".");
  const sign = (exp: number) =>
    createHmac("sha256", appEnv.SECRET_KEY).update(`link:${jti}:panel_login:${exp}`).digest("hex");
  const past = Math.floor(Date.now() / 1000) - 60;
  const expired = `${jti}.${past}.${sign(past)}`;
  expect((await a.get(`/panel/entrar/${expired}`)).status()).toBe(410);
  expect((await a.post(`/panel/entrar/${expired}`, { headers: originHeader })).status()).toBe(410);
  const stretched = `${jti}.${past + 86400 * 30}.${token.split(".")[2]}`;
  expect((await a.get(`/panel/entrar/${stretched}`)).status()).toBe(410);
  expect((await a.get(`/panel/entrar/${token}`)).status()).toBe(200); // the real one still works
  // a link of another purpose does not open the panel
  const other = (await a.get(`/panel/entrar/${jti}.1.x`)).status();
  expect(other).toBe(410);
  await a.dispose();
});

test("session cookies: forged valid ones work, expired, tampered and wrong-key ones do not", async () => {
  const a = await ctx();
  const dash = (cookie?: string) =>
    a.get("/panel", { maxRedirects: 0, headers: cookie ? { cookie: `sos_panel=${cookie}` } : {} });
  const ok = await dash(forgedCookie(orgId, 7000));
  expect(ok.status()).toBe(200);
  for (const bad of [
    forgedCookie(orgId, -10),
    forgedCookie(orgId, 7000, "otra-clave-otra-clave-otra-clave-otra"),
    forgedCookie(orgId, 7000).replace(/.$/, (c) => (c === "a" ? "b" : "a")),
    "basura",
  ]) {
    const res = await dash(bad);
    expect([302, 303, 401, 403]).toContain(res.status());
  }
  const none = await dash();
  expect([302, 303, 401]).toContain(none.status());
  if ([302, 303].includes(none.status())) expect(none.headers()["location"]).toContain("/panel/acceso");
  await a.dispose();
});

test("an invalid or missing Origin is refused on every state change", async () => {
  const a = await ctx();
  for (const headers of [{ origin: "https://evil.example" }, {}, { origin: "null" }]) {
    const res = await postForm(a, "/panel/acceso", { email: ORG.email }, headers);
    expect(res.status()).toBe(403);
  }
  await panelLogin(a, ORG.email);
  const bad = await a.post("/panel/salir", { headers: { origin: "https://evil.example" }, maxRedirects: 0 });
  expect(bad.status()).toBe(403);
  expect((await a.get("/panel")).status()).toBe(200);
  await a.dispose();
});

test("logging out revokes the session even for a copied cookie", async () => {
  const a = await ctx();
  await panelLogin(a, ORG.email);
  const state = await a.storageState();
  const cookie = state.cookies.find((c) => c.name === "sos_panel")!.value;
  const out = await a.post("/panel/salir", { headers: originHeader, maxRedirects: 0 });
  expect([200, 302, 303]).toContain(out.status());
  const copy = await a.get("/panel", { maxRedirects: 0, headers: { cookie: `sos_panel=${cookie}` } });
  expect([302, 303, 401]).toContain(copy.status());
  await a.dispose();
});

test("access requests are limited per address", async () => {
  const a = await ctx();
  const email = "limite@sos-e2e.com";
  const codes: number[] = [];
  for (let i = 0; i < 5; i++) codes.push((await postForm(a, "/panel/acceso", { email }, originHeader)).status());
  expect(codes.slice(0, 3)).toEqual([200, 200, 200]);
  expect(codes).toContain(429);
  await a.dispose();
});

test("browser: ask for the link, open it from the mail, land on the panel", async ({ page }) => {
  await page.context().setExtraHTTPHeaders({ "x-forwarded-for": freshIp() });
  const known = (await mailsTo(ORG.email)).map((m) => m.ID);
  await page.goto("/panel/acceso");
  await page.fill('input[name="email"]', ORG.email);
  await page.locator("form button[type=submit], form input[type=submit]").first().click();
  await expect(page.locator("body")).toContainText(/Revisa tu correo/);
  const newest = await waitForMail(ORG.email, /Enlace de acceso/, 8000, known);
  await page.goto(linkIn(newest, "panel/entrar").path);
  await page.locator("form button[type=submit]").first().click();
  await expect(page).toHaveURL(/\/panel$/);
  await expect(page.locator("body")).toContainText(ORG.name);
  expect(sourceIdByEmail(ORG.email)).toBe(orgId);
});
