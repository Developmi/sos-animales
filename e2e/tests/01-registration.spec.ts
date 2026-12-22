import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  BASE, adminSession, confirmOrgEmail, freshIp, linkIn, mailsTo, registerOrg, resetState,
  sourceIdByEmail, sql, verifyOrg, waitForMail, postForm, originHeader,
} from "../helpers";

let visitor: APIRequestContext;
let admin: APIRequestContext;

test.beforeAll(async () => {
  await resetState();
  visitor = await pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  admin = await pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  await adminSession(admin);
});
test.afterAll(async () => { await visitor.dispose(); await admin.dispose(); });

const ORG = { name: "Huellitas del Valle", email: "huellitas@sos-e2e.com" };

test("a foundation registers in the browser and the confirmation mail arrives", async ({ page }) => {
  await page.goto("/sources/register");
  await page.fill('input[name="name"]', ORG.name);
  await page.selectOption("#source-type", "verified_shelter");
  await page.selectOption("#source-dept", { label: "Antioquia" });
  await page.selectOption("#source-muni", { label: "Medellín" });
  await page.fill('input[name="contact_email"]', ORG.email);
  await page.check('input[name="accept_terms"]');
  await page.getByRole("button", { name: /registr|enviar/i }).click();
  await expect(page.locator("body")).toContainText(/correo|confirm/i);
  const mail = await waitForMail(ORG.email, /confirm/i);
  expect(linkIn(mail, "sources/confirm").token.length).toBeGreaterThan(20);
  expect(sql(`SELECT status FROM sources WHERE contact_email='${ORG.email}'`)).toBe("unconfirmed");
});

test("unconfirmed organization is invisible everywhere", async () => {
  const id = sourceIdByEmail(ORG.email);
  expect((await visitor.get(`/sources/${id}`)).status()).toBe(404);
  expect(await (await visitor.get("/sources")).text()).not.toContain(ORG.name);
  expect(await (await visitor.get("/datos/fundaciones.csv").catch(() => visitor.get("/datos"))).text()).not.toContain(ORG.name);
  const html = await (await visitor.get("/sources/register")).text();
  expect(html).not.toContain(ORG.name);
});

test("confirming by link: GET changes nothing, POST makes it pending and still invisible", async () => {
  const mail = await waitForMail(ORG.email, /confirm/i);
  const { path } = linkIn(mail, "sources/confirm");
  const id = sourceIdByEmail(ORG.email);
  expect((await visitor.get(path)).status()).toBe(200);
  expect(sql(`SELECT status FROM sources WHERE id=${id}`)).toBe("unconfirmed");
  expect((await visitor.post(path)).status()).toBe(200);
  expect(sql(`SELECT status FROM sources WHERE id=${id}`)).toBe("pending");
  // the link is spent
  expect((await visitor.post(path)).status()).toBe(410);
  expect((await visitor.get(path)).status()).toBe(410);
  // admin is told
  await waitForMail("admin@sos-e2e.com", /por validar/i);
  // pending: hidden
  expect((await visitor.get(`/sources/${id}`)).status()).toBe(404);
  expect(await (await visitor.get("/sources")).text()).not.toContain(ORG.name);
});

test("admin validates: the foundation gets a mail and becomes public", async () => {
  const id = sourceIdByEmail(ORG.email);
  await verifyOrg(admin, id);
  expect(sql(`SELECT status FROM sources WHERE id=${id}`)).toBe("verified");
  await waitForMail(ORG.email, /verificada/i);
  const profile = await visitor.get(`/sources/${id}`);
  expect(profile.status()).toBe(200);
  expect(await profile.text()).toContain(ORG.name);
  expect(await (await visitor.get("/sources")).text()).toContain(ORG.name);
});

test("admin rejects with a reason: it is required, mailed, and the org stays hidden", async () => {
  const org = { name: "Refugio Dudoso", email: "dudoso@sos-e2e.com" };
  expect((await registerOrg(visitor, org)).status()).toBe(200);
  await confirmOrgEmail(visitor, org.email);
  const id = sourceIdByEmail(org.email);
  const noReason = await admin.post(`/admin/sources/${id}/reject`, { form: { reason: "  " }, headers: originHeader, maxRedirects: 0 });
  expect(noReason.status()).toBe(400);
  const ok = await admin.post(`/admin/sources/${id}/reject`, {
    form: { reason: "No pudimos comprobar el NIT" }, headers: originHeader, maxRedirects: 0,
  });
  expect(ok.status()).toBe(303);
  expect(sql(`SELECT status FROM sources WHERE id=${id}`)).toBe("rejected");
  const mail = await waitForMail(org.email, /Sobre el registro/i);
  expect(mail.Text).toContain("No pudimos comprobar el NIT");
  expect((await visitor.get(`/sources/${id}`)).status()).toBe(404);
  // cannot reject twice
  expect((await admin.post(`/admin/sources/${id}/reject`, { form: { reason: "x" }, headers: originHeader, maxRedirects: 0 })).status()).toBe(409);
});

test("registration validation and consent", async () => {
  const noTerms = await postForm(visitor, "/sources/register", {
    name: "Sin Consentimiento", type: "community", municipality: "Medellín", department: "Antioquia",
    contact_email: "sin@sos-e2e.com",
  });
  expect(noTerms.status()).toBeGreaterThanOrEqual(400);
  const badEmail = await registerOrg(visitor, { name: "Correo Malo", email: "no-es-correo" });
  expect(badEmail.status()).toBe(400);
  expect(sql("SELECT count(*) FROM sources WHERE name IN ('Sin Consentimiento','Correo Malo')")).toBe("0");
});

test("admin endpoints need the admin cookie", async () => {
  const id = sourceIdByEmail(ORG.email);
  const post = await visitor.post(`/admin/sources/${id}/verify`, { headers: originHeader, maxRedirects: 0 });
  expect([302, 401]).toContain(post.status());
  const get = await visitor.get("/admin/sources", { maxRedirects: 0 });
  expect([302, 401]).toContain(get.status());
  if (get.status() === 302) expect(get.headers()["location"]).toContain("/auth/login");
  expect(sql(`SELECT status FROM sources WHERE id=${id}`)).toBe("verified");
});

test("admin login: wrong password is refused", async () => {
  const bad = await visitor.post("/auth/login", { form: { password: "nope" }, maxRedirects: 0 });
  expect(bad.status()).toBe(400);
  void originHeader; void mailsTo;
});
