import { APIRequestContext } from "@playwright/test";
import { test, expect } from "./fixtures";
import {
  ADMIN_PASSWORD, adminSession, apiContext, clearLimits, confirmOrgEmail, createAnimal, freshIp, originHeader,
  panelLogin, registerOrg, resetState, sourceIdByEmail, sql, verifyOrg, waitForMail, animalIdByName,
} from "../helpers";

let admin: APIRequestContext;
test.beforeAll(async () => { await resetState(); admin = await apiContext(); await adminSession(admin); });
test.afterAll(async () => { await admin.dispose(); });

test("admin signs in from the browser: Secure, HttpOnly cookie, dashboard and pending list", async ({ page, problems }) => {
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/auth/login");
  await page.fill('input[name="password"]', ADMIN_PASSWORD);
  await page.locator("form button[type=submit]").first().click();
  await expect(page).toHaveURL(/\/admin\/?$/);
  const cookie = (await page.context().cookies()).find((c) => c.name === "access_token");
  expect(cookie?.secure, "admin cookie is Secure").toBe(true);
  expect(cookie?.httpOnly).toBe(true);
  await page.goto("/admin/sources");
  await expect(page.locator("main")).toBeVisible();
  expect(problems.console, problems.console.join("\n")).toEqual([]);
});

test("the admin area is closed without a session", async () => {
  const anon = await apiContext();
  for (const url of ["/admin/", "/admin/sources", "/admin/animals", "/admin/sterilizations"]) {
    const res = await anon.get(url, { maxRedirects: 0 });
    expect([302, 303, 401, 403], url).toContain(res.status());
  }
  expect((await anon.post("/admin/sources/1/verify", { headers: originHeader, maxRedirects: 0 })).status()).toBeGreaterThanOrEqual(300);
  await anon.dispose();
});

test("a pending organization can be rejected with a reason and the applicant is told", async () => {
  const anon = await apiContext();
  const email = "rechazada@sos-e2e.com";
  expect((await registerOrg(anon, { name: "Fundación Dudosa", email })).status()).toBe(200);
  await confirmOrgEmail(anon, email);
  const id = sourceIdByEmail(email);
  const res = await admin.post(`/admin/sources/${id}/reject`, { headers: originHeader, form: { reason: "No pudimos verificar la organización" }, maxRedirects: 0 });
  expect(res.status()).toBeLessThan(400);
  expect(sql(`SELECT status FROM sources WHERE id=${id}`)).toBe("rejected");
  const mail = await waitForMail(email, /./, 8000, []);
  expect(mail).toBeTruthy();
  expect(await (await anon.get(`/sources/${id}`)).status()).toBe(404);
  await anon.dispose();
});

test("moderation: the admin removes an animal and it disappears from the public list", async () => {
  const anon = await apiContext();
  const email = "buenos@sos-e2e.com";
  expect((await registerOrg(anon, { name: "Buenos Amigos", email })).status()).toBe(200);
  await confirmOrgEmail(anon, email);
  await verifyOrg(admin, sourceIdByEmail(email));
  const panel = await apiContext();
  await panelLogin(panel, email);
  expect((await createAnimal(panel, { name: "Moderado" })).status()).toBe(303);
  const id = animalIdByName("Moderado", email);
  expect(await (await anon.get("/animals/list")).text()).toContain("Moderado");
  const del = await admin.post(`/admin/animals/${id}/delete`, { headers: originHeader, maxRedirects: 0 });
  expect(del.status()).toBeLessThan(400);
  expect(await (await anon.get("/animals/list")).text()).not.toContain("Moderado");
  await panel.dispose(); await anon.dispose();
});

test("wrong passwords are refused and the sixth attempt in a minute is rate limited; a right one still needs the limit to expire", async () => {
  clearLimits();
  const attacker = await apiContext(freshIp());
  const codes: number[] = [];
  for (let i = 0; i < 7; i++) {
    codes.push((await attacker.post("/auth/login", { form: { password: `wrong-${i}` }, maxRedirects: 0 })).status());
  }
  expect(codes.slice(0, 5)).toEqual([400, 400, 400, 400, 400]);
  expect(codes.slice(5).every((c) => c === 429)).toBe(true);
  // the right password from the locked address is refused too
  expect((await attacker.post("/auth/login", { form: { password: ADMIN_PASSWORD }, maxRedirects: 0 })).status()).toBe(429);
  // another visitor is not affected
  const other = await apiContext(freshIp());
  expect((await other.post("/auth/login", { form: { password: ADMIN_PASSWORD }, maxRedirects: 0 })).status()).toBe(302);
  await attacker.dispose(); await other.dispose();
});

test("logout clears the admin session", async () => {
  const a = await apiContext();
  await adminSession(a);
  expect((await a.get("/admin/", { maxRedirects: 0 })).status()).toBe(200);
  await a.post("/auth/logout", { headers: originHeader, maxRedirects: 0 });
  expect((await a.get("/admin/", { maxRedirects: 0 })).status()).toBeGreaterThanOrEqual(300);
  await a.dispose();
});
