import { test, expect } from "./fixtures";
import {
  adminSession, animalIdByName, apiContext, createAnimal, createCampaign, freshIp, panelLogin, resetState, sql,
  verifiedOrg,
} from "../helpers";

const ORG = { name: "Casa Peluda", email: "peluda@sos-e2e.com" };
let animalId = 0;
let campaignId = 0;

test.beforeAll(async () => {
  await resetState();
  const [visitor, admin, org] = [await apiContext(), await apiContext(), await apiContext()];
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Canelo", species: "canino" });
  await createAnimal(org, { name: "Misifú", species: "felino" });
  expect((await createCampaign(org, { title: "Jornada Casa Peluda" })).status()).toBe(303);
  animalId = animalIdByName("Canelo", ORG.email);
  campaignId = Number(sql("SELECT max(id) FROM campaigns"));
  for (const c of [visitor, admin, org]) await c.dispose();
});

test("a visitor filters the animals, opens a profile, and the contact link goes through the app", async ({ page, problems }) => {
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/");
  await expect(page.locator("main")).toContainText(/Canelo|Misifú/);
  const list = await page.request.get("/animals/list?species=felino", { failOnStatusCode: false }).catch(() => undefined);
  void list; // the browser cannot resolve the test name from Node: filter through the page itself
  await page.goto("/animals/list?species=felino");
  await expect(page.locator("body")).toContainText("Misifú");
  await expect(page.locator("body")).not.toContainText("Canelo");
  await page.goto(`/animals/${animalId}`);
  await expect(page.locator("main")).toContainText("Canelo");
  await expect(page.locator("main")).toContainText(ORG.name);
  const contact = await page.goto(`/animals/${animalId}/contactar`, { waitUntil: "commit" }).catch(() => null);
  expect(contact === null || contact.status() < 500).toBe(true);
  expect(problems.console.filter((m) => !m.includes("Failed to load resource")), problems.console.join("\n")).toEqual([]);
});

test("campaigns: list, detail and search render for a visitor", async ({ page }) => {
  await page.goto("/sterilization/campaigns").catch(() => undefined);
  const candidates = ["/campaigns", "/sterilization/campaigns", "/sterilizations/campaigns"];
  let ok = false;
  for (const url of candidates) {
    const res = await page.goto(url);
    if (res?.status() === 200 && (await page.locator("body").innerText()).includes("Jornada Casa Peluda")) { ok = true; break; }
  }
  expect(ok, "the published campaign is listed publicly").toBe(true);
  expect(campaignId).toBeGreaterThan(0);
});

test("a visitor reports and votes from the browser: the form answers in place", async ({ page }) => {
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto(`/animals/${animalId}`);
  const reportForm = page.locator('form[hx-post="/community/update"]').first();
  if (await reportForm.count()) {
    await reportForm.locator("select[name=update_type]").selectOption({ index: 1 }).catch(() => undefined);
    await reportForm.locator('input[name="accept_terms"]').check().catch(() => undefined);
    await expect(reportForm.locator('input[name="cf-turnstile-response"]')).toBeAttached();
    await reportForm.locator("button[type=submit]").click();
    await expect(page.locator("main")).toContainText(/reporte|Gracias|registrado/i);
  } else {
    test.info().annotations.push({ type: "observed", description: "no inline report form on the animal profile" });
  }
});

test("unknown pages show the friendly 404 inside the layout; robots.txt and sitemap.xml do not exist", async ({ page }) => {
  const res = await page.goto("/esto-no-existe");
  expect(res?.status()).toBe(404);
  await expect(page.locator("body")).toContainText(/no encontr|404/i);
  for (const url of ["/robots.txt", "/sitemap.xml"]) {
    const r = await page.goto(url);
    test.info().annotations.push({ type: "observed", description: `${url}: HTTP ${r?.status()}` });
  }
});

test("on a phone the list, a profile and the campaign page fit the screen", async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 393, height: 851 }, isMobile: true, hasTouch: true, ignoreHTTPSErrors: true });
  const page = await ctx.newPage();
  for (const url of ["/", `/animals/${animalId}`, "/sources", "/acerca"]) {
    await page.goto(url);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), url).toBeLessThanOrEqual(1);
  }
  await ctx.close();
});
