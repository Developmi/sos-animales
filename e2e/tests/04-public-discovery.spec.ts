import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  BASE, adminSession, animalIdByName, clearLimits, createAnimal, createCampaign, freshIp,
  panelLogin, photo, registerOrg, confirmOrgEmail, resetState, sql, verifiedOrg,
} from "../helpers";

const ORG = { name: "Casa Gatuna", email: "gatuna@sos-e2e.com" };
const HIDDEN = { name: "Fundación Oculta", email: "oculta@sos-e2e.com" };
const PHONE = "+573001234567";
let org: APIRequestContext, visitor: APIRequestContext, admin: APIRequestContext;
let orgId = 0;
const ctx = () => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });

test.beforeAll(async () => {
  await resetState();
  [org, visitor, admin] = [await ctx(), await ctx(), await ctx()];
  await adminSession(admin);
  orgId = await verifiedOrg(visitor, admin, { ...ORG, municipality: "Bogotá D.C.", department: "Bogotá" });
  sql(`UPDATE sources SET contact_whatsapp='${PHONE}' WHERE id=${orgId}`);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Garfield", species: "felino", municipality: "Bogotá D.C.", description: `Escríbeme a ${ORG.email} o llama al 300 123 4567` }, [photo("cat.png", "image/png")]);
  await createAnimal(org, { name: "=HYPERLINK(1)", species: "canino", municipality: "Medellín" });
  await createCampaign(org, { title: "Jornada pública Bogotá", municipality: "Bogotá D.C." });
  // a pending organization with an animal inserted straight into the database
  await registerOrg(visitor, HIDDEN);
  await confirmOrgEmail(visitor, HIDDEN.email);
});
test.afterAll(async () => { for (const c of [org, visitor, admin]) await c.dispose(); });
test.beforeEach(() => clearLimits());

test("search filters by species and municipality", async () => {
  const felines = await (await visitor.get("/animals/list?species=felino")).text();
  expect(felines).toContain("Garfield");
  expect(felines).not.toContain("HYPERLINK");
  const medellin = await (await visitor.get("/animals/list?municipality=Medell%C3%ADn")).text();
  expect(medellin).toContain("HYPERLINK");
  expect(medellin).not.toContain("Garfield");
  const none = await visitor.get("/animals/list?species=canino&municipality=Bogot%C3%A1%20D.C.");
  expect(none.status()).toBe(200);
  expect((await visitor.get("/animals/list?species=dragon")).status()).toBeLessThan(500);
});

test("browser: the catalog loads and a card opens the profile", async ({ page }) => {
  await page.context().setExtraHTTPHeaders({ "x-forwarded-for": freshIp() });
  await page.goto("/animals/");
  const card = page.locator(".pet-card", { hasText: "Garfield" });
  await expect(card).toBeVisible();
  await card.click();
  await expect(page).toHaveURL(/\/animals\/\d+$/);
  await expect(page.locator("body")).toContainText("Garfield");
  await expect(page.locator("body")).toContainText(ORG.name);
});

test("profile pages carry Open Graph with absolute URLs (animal, organization, campaign)", async () => {
  const animal = animalIdByName("Garfield");
  const campaign = Number(sql("SELECT id FROM campaigns LIMIT 1"));
  for (const path of [`/animals/${animal}`, `/sources/${orgId}`, `/sterilization/campaigns/${campaign}`]) {
    const html = await (await visitor.get(path)).text();
    for (const tag of ["og:title", "og:description", "og:url"]) expect(html, `${path} ${tag}`).toContain(`property="${tag}"`);
    expect(html).toContain(`property="og:url" content="${BASE}${path}"`);
  }
  const html = await (await visitor.get(`/animals/${animal}`)).text();
  const image = html.match(/property="og:image" content="([^"]+)"/)![1];
  expect(image).toMatch(new RegExp(`^${BASE}/`));
  expect((await visitor.get(image)).headers()["content-type"]).toContain("image/webp");
});

test("CSV exports: public rows only, no emails or phones, formulas neutralised", async () => {
  const index = await visitor.get("/datos");
  expect(index.status()).toBe(200);
  const animals = await visitor.get("/datos/animales.csv");
  expect(animals.status()).toBe(200);
  expect(animals.headers()["content-type"]).toContain("text/csv");
  expect(animals.headers()["content-disposition"]).toContain("sos-animales-animales.csv");
  const csv = await animals.text();
  expect(csv.split("\n")[0]).toContain("nombre");
  expect(csv).toContain("Garfield");
  expect(csv).toContain(ORG.name);
  expect(csv).not.toContain(ORG.email);
  expect(csv).not.toContain("Escr");
  expect(csv).not.toMatch(/\d{3}[ .-]?\d{3}[ .-]?\d{4}/);
  expect(csv).toContain("'=HYPERLINK(1)");

  for (const name of ["campanas", "fundaciones"]) {
    const body = await (await visitor.get(`/datos/${name}.csv`)).text();
    expect(body).not.toContain(ORG.email);
    expect(body).not.toContain(HIDDEN.name);
    expect(body).not.toContain(PHONE);
    expect(body).not.toContain("3001234567");
  }
  expect(await (await visitor.get("/datos/fundaciones.csv")).text()).toContain(ORG.name);
  expect((await visitor.get("/datos/nada.csv")).status()).toBe(404);
});

test("contact redirects go out through the server and the pending org stays hidden", async () => {
  const animal = animalIdByName("Garfield");
  const wa = await visitor.get(`/animals/${animal}/contactar?canal=whatsapp`, { maxRedirects: 0 });
  expect([302, 303, 307]).toContain(wa.status());
  expect(wa.headers()["location"]).toMatch(/wa\.me|whatsapp/);
  expect((await visitor.get(`/animals/${animal}/contactar?canal=fax`, { maxRedirects: 0 })).status()).toBe(422);
  const hiddenId = Number(sql(`SELECT id FROM sources WHERE contact_email='${HIDDEN.email}'`));
  expect((await visitor.get(`/sources/${hiddenId}`)).status()).toBe(404);
  expect(await (await visitor.get("/sources")).text()).not.toContain(HIDDEN.name);
});

test("legal pages answer", async () => {
  for (const p of ["/legal/privacy", "/legal/cookies", "/legal/terms", "/legal/data-processing", "/", "/sterilization/campaigns"]) {
    const res = await visitor.get(p);
    expect(res.status(), p).toBe(200);
  }
});
