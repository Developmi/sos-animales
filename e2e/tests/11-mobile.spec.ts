import { test, expect, devices, request as pwRequest, Page, APIRequestContext } from "@playwright/test";
import { BASE, adminSession, animalIdByName, createAnimal, createCampaign, freshIp, panelLogin, resetState, verifiedOrg, clearLimits } from "../helpers";

// A phone: 393x727 CSS pixels, touch, mobile user agent.
test.use({ ...devices["Pixel 5"], baseURL: BASE });

const ORG = { name: "Fundación Móvil", email: "movil@sos-e2e.com" };
let panelCookies: Awaited<ReturnType<APIRequestContext["storageState"]>>["cookies"] = [];
let animal = 0, campaign = 0;

test.beforeAll(async () => {
  await resetState();
  const ctx = () => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  const [visitor, org, admin] = [await ctx(), await ctx(), await ctx()];
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Rocky Móvil", description: "Un perro con un nombre bastante largo para probar el desborde ".repeat(3) });
  animal = animalIdByName("Rocky Móvil");
  await createCampaign(org, { title: "Jornada de esterilización con un título muy largo para teléfonos pequeños" });
  campaign = 1;
  panelCookies = (await org.storageState()).cookies;
  for (const c of [visitor, org, admin]) await c.dispose();
  clearLimits();
});

async function overflow(page: Page) {
  return page.evaluate(() => {
    const vw = document.documentElement.clientWidth;
    const wide: string[] = [];
    document.querySelectorAll<HTMLElement>("body *").forEach((el) => {
      const r = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      if (r.width > 0 && r.right > vw + 1 && style.position !== "fixed" && style.visibility !== "hidden") {
        // ignore anything inside a deliberate horizontal scroller
        let p: HTMLElement | null = el.parentElement, scroller = false;
        while (p) { const o = getComputedStyle(p).overflowX; if (o === "auto" || o === "scroll" || o === "hidden") { scroller = true; break; } p = p.parentElement; }
        if (!scroller) wide.push(`${el.tagName.toLowerCase()}.${(el.className || "").toString().split(" ")[0]} right=${Math.round(r.right)}`);
      }
    });
    return { scrollWidth: document.documentElement.scrollWidth, vw, wide: wide.slice(0, 8) };
  });
}

async function smallTargets(page: Page) {
  return page.evaluate(() => {
    const small: string[] = [];
    document.querySelectorAll<HTMLElement>("button, input[type=submit], input[type=checkbox], select, input:not([type=hidden]):not([type=checkbox]):not([type=file]), textarea, a.btn-primary, a[class*=btn]").forEach((el) => {
      const r = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      if (r.width === 0 || r.height === 0 || style.visibility === "hidden") return;
      const label = `${el.tagName.toLowerCase()}[${(el as HTMLInputElement).name || el.textContent?.trim().slice(0, 20) || el.className}]`;
      const isCheckbox = (el as HTMLInputElement).type === "checkbox";
      if (isCheckbox) return; // the tap target of a checkbox is its label, checked in its own test
      // Buttons and fields: ~44 px guidance, 40 accepted. Plain links: WCAG 2.2 AA target size is 24 px.
      const min = el.tagName === "A" ? 24 : 40;
      if (r.height < min || r.width < min) small.push(`${label} ${Math.round(r.width)}x${Math.round(r.height)}`);
    });
    return small;
  });
}

const PUBLIC = () => [
  ["registration form", "/sources/register"],
  ["catalog", "/animals/"],
  ["animal profile", `/animals/${animal}`],
  ["campaign page", `/sterilization/campaigns/${campaign}`],
  ["organization list", "/sources"],
  ["home", "/"],
] as const;

for (const [name, path] of [
  ["registration form", "/sources/register"], ["catalog", "/animals/"], ["home", "/"], ["panel access form", "/panel/acceso"],
] as const) {
  test(`phone: ${name} has no horizontal overflow and usable controls`, async ({ page }) => {
    await page.goto(path);
    await page.waitForLoadState("load");
    const o = await overflow(page);
    expect(o.scrollWidth, `${path} scrolls sideways: ${o.wide.join(", ")}`).toBeLessThanOrEqual(o.vw + 1);
    expect(o.wide, path).toEqual([]);
    expect(await page.locator('meta[name="viewport"]').getAttribute("content")).toContain("width=device-width");
    expect(await smallTargets(page), `${path} has controls under 40 px`).toEqual([]);
  });
}

test("phone: animal profile and campaign page fit the screen", async ({ page }) => {
  for (const [, path] of PUBLIC().filter(([n]) => ["animal profile", "campaign page", "organization list"].includes(n))) {
    await page.goto(path);
    await page.waitForLoadState("load");
    const o = await overflow(page);
    expect(o.scrollWidth, `${path}: ${o.wide.join(", ")}`).toBeLessThanOrEqual(o.vw + 1);
    expect(await smallTargets(page), path).toEqual([]);
  }
});

test("phone: the registration form can be filled and submitted by touch", async ({ page }) => {
  await page.context().setExtraHTTPHeaders({ "x-forwarded-for": freshIp() });
  await page.goto("/sources/register");
  await page.fill('input[name="name"]', "Registro Táctil");
  await page.selectOption("#source-type", "community");
  await page.selectOption("#source-dept", { label: "Antioquia" });
  await page.selectOption("#source-muni", { label: "Medellín" });
  await page.fill('input[name="contact_email"]', "tactil@sos-e2e.com");
  await page.locator('input[name="accept_terms"]').tap();
  const submit = page.getByRole("button", { name: /registr|enviar/i });
  await submit.scrollIntoViewIfNeeded();
  await submit.tap();
  await expect(page.locator("body")).toContainText(/correo|confirm/i);
});

test("phone: the panel dashboard, animal form and campaign form fit and are usable", async ({ browser }) => {
  const context = await browser.newContext({ ...devices["Pixel 5"], baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  await context.addCookies(panelCookies);
  const page = await context.newPage();
  for (const path of ["/panel", `/panel/animales/${animal}`, "/panel/animales/nuevo", "/panel/jornadas/nueva", "/panel/perfil"]) {
    const res = await page.goto(path);
    expect(res?.status(), path).toBe(200);
    await page.waitForLoadState("load");
    const o = await overflow(page);
    expect(o.scrollWidth, `${path}: ${o.wide.join(", ")}`).toBeLessThanOrEqual(o.vw + 1);
    expect(await smallTargets(page), path).toEqual([]);
  }
  await context.close();
});

test("phone: text inputs are 16 px or larger so iOS does not zoom on focus", async ({ page }) => {
  test.fail(true, "Finding: .form-control is 14 px (app/static/css/sos-animales.css), so iOS Safari zooms the page on focus");
  await page.goto("/sources/register");
  const tiny = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>("input:not([type=hidden]):not([type=checkbox]), select, textarea")]
      .filter((el) => parseFloat(getComputedStyle(el).fontSize) < 16)
      .map((el) => `${el.tagName.toLowerCase()}[${(el as HTMLInputElement).name}] ${getComputedStyle(el).fontSize}`));
  expect(tiny).toEqual([]);
});

test("phone: a checkbox's label is a 24 px (WCAG 2.2 AA) tap target", async ({ browser }) => {
  const context = await browser.newContext({ ...devices["Pixel 5"], baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  await context.addCookies(panelCookies);
  const page = await context.newPage();
  await page.goto("/panel/animales/nuevo");
  const box = await page.locator('label:has(input[name="is_sterilized"])').boundingBox();
  expect(box!.height).toBeGreaterThanOrEqual(24);
  await context.close();
});
