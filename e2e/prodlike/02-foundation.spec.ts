import { APIRequestContext, request as pwRequest } from "@playwright/test";
import { test, expect } from "./fixtures";
import {
  BASE, adminSession, apiContext, animalIdByName, createAnimal, createCampaign, freshIp, linkIn, mailsTo, originHeader,
  panelLogin, photo, resetState, sql, verifyOrg, waitForMail, webpChunks, sourceIdByEmail,
} from "../helpers";

const ORG = { name: "Huellas del Prado", email: "huellas@sos-e2e.com" };
let admin: APIRequestContext;
let panel: APIRequestContext;

test.beforeAll(async () => {
  await resetState();
  admin = await apiContext();
  await adminSession(admin);
  panel = await apiContext();
});
test.afterAll(async () => { await admin.dispose(); await panel.dispose(); });

/** The media origin (R2's public domain), reached by address with its own Host header. */
async function mediaContext(): Promise<APIRequestContext> {
  return pwRequest.newContext({ baseURL: BASE, ignoreHTTPSErrors: true, extraHTTPHeaders: { host: "media.sos.e2e.test" } });
}

/** A valid JPEG padded with trailing bytes up to `bytes`, to exercise the upload limits with real images. */
function padded(bytes: number) {
  const base = photo();
  return { ...base, name: `big-${bytes}.jpg`, buffer: Buffer.concat([base.buffer, Buffer.alloc(bytes - base.buffer.length)]) };
}

test("a foundation registers in the browser; the confirmation mail is captured and the link works", async ({ page, problems }) => {
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/sources/register");
  await page.fill('input[name="name"]', ORG.name);
  await page.selectOption("#source-type", "verified_shelter");
  await page.selectOption("#source-dept", { label: "Antioquia" });
  await page.selectOption("#source-muni", { label: "Medellín" });
  await page.fill('input[name="contact_email"]', ORG.email);
  await page.check('input[name="accept_terms"]');
  await expect(page.locator('input[name="cf-turnstile-response"]')).toBeAttached();
  await page.getByRole("button", { name: /registr|enviar/i }).click();
  await expect(page.locator("body")).toContainText(/correo|confirm/i);

  const mail = await waitForMail(ORG.email, /confirm/i);
  expect(mail.Text).toContain("https://sos.e2e.test/sources/confirm/");
  await page.goto(linkIn(mail, "sources/confirm").path);
  await page.locator("form button[type=submit]").first().click();
  expect(sql(`SELECT status FROM sources WHERE contact_email='${ORG.email}'`)).toBe("pending");
  await waitForMail("admin@sos-e2e.com", /por validar/i);
  expect(problems.console, problems.console.join("\n")).toEqual([]);
});

test("the admin approves it and the organization becomes public", async () => {
  const id = sourceIdByEmail(ORG.email);
  await verifyOrg(admin, id);
  const visitor = await apiContext();
  expect(await (await visitor.get("/sources")).text()).toContain(ORG.name);
  await visitor.dispose();
  await waitForMail(ORG.email, /verificad|aprobad|validad/i).catch(() => undefined);
});

test("panel access by magic link in the browser; the spent link is refused", async ({ page }) => {
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/panel/acceso");
  await page.fill('input[name="email"]', ORG.email);
  await expect(page.locator('input[name="cf-turnstile-response"]')).toBeAttached();
  await page.locator("form button[type=submit]").first().click();
  await expect(page.locator("body")).toContainText(/Revisa tu correo/);
  const mail = await waitForMail(ORG.email, /Enlace de acceso/i);
  const { path } = linkIn(mail, "panel/entrar");
  await page.goto(path);
  await page.locator("form button[type=submit]").first().click();
  await expect(page.locator("body")).toContainText(ORG.name);
  const cookie = (await page.context().cookies()).find((c) => c.name.includes("panel"));
  expect(cookie?.secure, "panel cookie is Secure").toBe(true);
  expect(cookie?.httpOnly).toBe(true);
  // the same link, again, in a fresh browser context
  const other = await apiContext();
  expect((await other.post(path, { headers: originHeader, maxRedirects: 0 })).status()).toBeGreaterThanOrEqual(400);
  await other.dispose();
});

test("publishing an animal with a real photo stores it in the S3 bucket and serves it from the media origin", async ({ page, problems }) => {
  await panelLogin(panel, ORG.email);
  const cookies = await panel.storageState();
  await page.context().addCookies(cookies.cookies.map((c) => ({ ...c, domain: "sos.e2e.test", secure: true })));
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/panel/animales/nuevo");
  await page.fill('input[name="name"]', "Rocky");
  await page.selectOption('select[name="species"]', "canino");
  await page.selectOption("#municipality", { label: "Medellín" });
  await page.fill('textarea[name="description"]', "Publicado desde el navegador");
  await page.setInputFiles('input[name="fotos"]', "fixtures/dog-gps.jpg");
  await page.locator("form button[type=submit]").last().click();
  await page.waitForURL((u) => !u.pathname.endsWith("/nuevo"), { timeout: 15_000 }).catch(() => undefined);
  const id = animalIdByName("Rocky", ORG.email);
  expect(id, `animal not created; page says: ${(await page.locator("body").innerText()).slice(0, 400)}`).toBeGreaterThan(0);
  await expect(page.locator("body")).toContainText("Rocky");
  const url = sql(`SELECT foto_url FROM animal_profiles WHERE id=${id}`).replace(/[{}"]/g, "");
  expect(url).toMatch(/^https:\/\/media\.sos\.e2e\.test\/[0-9a-f]{32}\.webp$/);
  const media = await mediaContext();
  const res = await media.get(new URL(url).pathname);
  expect(res.status()).toBe(200);
  expect(res.headers()["content-type"]).toBe("image/webp");
  expect(res.headers()["cache-control"]).toContain("immutable");
  expect(webpChunks(await res.body())).not.toContain("EXIF");

  await page.goto(`/animals/${id}`);
  const images = page.locator('img[src^="https://media.sos.e2e.test/"]');
  expect(await images.count()).toBeGreaterThan(0);
  for (let i = 0; i < (await images.count()); i++) {
    await images.nth(i).scrollIntoViewIfNeeded();
    await expect.poll(() => images.nth(i).evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0), { timeout: 10_000 }).toBe(true);
  }
  await page.goto("/");
  expect(problems.console, problems.console.join("\n")).toEqual([]);
  // anonymous listing of the bucket is not possible, only reading known keys
  expect((await media.get("/")).status()).toBeGreaterThanOrEqual(400);
  await media.dispose();
});

test("bad uploads: not an image, over 5 MiB, wrong type; five 4.8 MiB photos fit in one form", async () => {
  const fake = { name: "fake.jpg", mimeType: "image/jpeg", buffer: Buffer.from("this is not an image".repeat(50)) };
  const notImage = await createAnimal(panel, { name: "Falso" }, [fake]);
  expect(notImage.status(), `Location: ${notImage.headers()["location"]}`).toBe(400);
  const tooBig = await createAnimal(panel, { name: "Enorme" }, [padded(5.3 * 1024 * 1024 | 0)]);
  expect([400, 413, 422]).toContain(tooBig.status());
  expect(sql("SELECT count(*) FROM animal_profiles WHERE name IN ('Falso','Enorme')")).toBe("0");
  const five = Array.from({ length: 5 }, (_, i) => ({ ...padded(4.8 * 1024 * 1024 | 0), name: `p${i}.jpg` }));
  const ok = await createAnimal(panel, { name: "Cinco" }, five);
  expect(ok.status()).toBe(303);
  const id = animalIdByName("Cinco", ORG.email);
  expect(Number(sql(`SELECT 1 + coalesce(cardinality(foto_urls),0) FROM animal_profiles WHERE id=${id}`))).toBe(5);
});

test("edit, retire and renew; the public list follows; a campaign is published", async () => {
  const id = animalIdByName("Rocky", ORG.email);
  const visitor = await apiContext();
  expect(await (await visitor.get("/animals/list")).text()).toContain("Rocky");
  expect((await panel.post(`/panel/animales/${id}/retirar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(await (await visitor.get("/animals/list")).text()).not.toContain("Rocky");
  expect((await panel.post(`/panel/animales/${id}/disponible`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect((await panel.post(`/panel/animales/${id}/renovar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(await (await visitor.get("/animals/list")).text()).toContain("Rocky");
  const camp = await createCampaign(panel, { title: "Jornada del Prado" });
  expect(camp.status()).toBe(303);
  expect(await (await visitor.get("/")).text()).toContain("Jornada del Prado");
  await visitor.dispose();
  expect((await mailsTo(ORG.email)).length).toBeGreaterThan(0);
});

test("on a phone: panel access and a new animal from a touch viewport", async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 393, height: 851 }, isMobile: true, hasTouch: true, ignoreHTTPSErrors: true, extraHTTPHeaders: { "x-test-client-ip": freshIp() } });
  const page = await ctx.newPage();
  await ctx.addCookies((await panel.storageState()).cookies.map((c) => ({ ...c, domain: "sos.e2e.test", secure: true })));
  await page.goto("/panel/animales/nuevo");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
  await page.fill('input[name="name"]', "Movil");
  await page.selectOption('select[name="species"]', "felino");
  await page.selectOption("#municipality", { label: "Medellín" });
  await page.setInputFiles('input[name="fotos"]', "fixtures/cat.png");
  await page.locator("form button[type=submit]").last().click();
  await expect(page.locator("body")).toContainText("Movil");
  await ctx.close();
});
