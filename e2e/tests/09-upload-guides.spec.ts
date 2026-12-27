import { readFileSync } from "node:fs";
import { test, expect } from "@playwright/test";
import { BASE, adminSession, apiContext, animalIdByName, freshIp, mailsTo, resetState, verifiedOrg, waitForMail } from "../helpers";

const ORG = { name: "Fundación Guías", email: "guias@sos-e2e.com" };
const TINY_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

test.beforeAll(async () => {
  await resetState();
  const visitor = await apiContext();
  const admin = await apiContext();
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  await visitor.dispose();
  await admin.dispose();
});

test("the photo form prints the real limits, previews files and explains each refusal", async ({ browser }) => {
  const context = await browser.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  const page = await context.newPage();
  const consoleErrors: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  const known = (await mailsTo(ORG.email)).map((m) => m.ID);
  await page.goto("/panel/acceso");
  await page.fill('input[name="email"]', ORG.email);
  await page.locator("form button[type=submit]").first().click();
  const mail = await waitForMail(ORG.email, /Enlace de acceso/, 8000, known);
  await page.goto(new URL(mail.Text.match(/https?:\/\/\S+\/panel\/entrar\/\S+/)![0]).pathname);
  await page.locator("form button[type=submit]").first().click();

  await page.goto("/panel/animales/nuevo");
  const guide = page.locator("#fotos-guide");
  await expect(guide).toContainText("JPG, PNG o WebP");
  await expect(guide).toContainText("5 MB");
  await expect(guide).toContainText("hasta 5 fotos");
  await expect(guide).toContainText("1200 × 900");
  await expect(page.locator("#age_months-hint")).toContainText("360");

  const big = Buffer.alloc(6 * 1024 * 1024, 1);
  await page.setInputFiles("#fotos", [
    { name: "dog-gps.jpg", mimeType: "image/jpeg", buffer: readFileSync("fixtures/dog-gps.jpg") },
    { name: "cat.png", mimeType: "image/png", buffer: readFileSync("fixtures/cat.png") },
    { name: "pesada.jpg", mimeType: "image/jpeg", buffer: big },
    { name: "notas.txt", mimeType: "text/plain", buffer: Buffer.from("hola") },
    { name: "diminuta.png", mimeType: "image/png", buffer: TINY_PNG },
  ]);
  const tiles = page.locator(".upload-tile");
  await expect(tiles).toHaveCount(3);
  const errors = page.locator("#fotos-error");
  await expect(errors).toBeVisible();
  await expect(errors).toContainText("pesada.jpg");
  await expect(errors).toContainText("máximo es 5,0 MB");
  await expect(errors).toContainText("notas.txt");
  await expect(errors).toContainText("no es JPG, PNG ni WebP");
  await expect(tiles.nth(2)).toContainText("puede verse borrosa");
  await expect(tiles.first()).toContainText("Principal");

  await tiles.nth(1).getByRole("button", { name: "Hacer principal" }).click();
  await expect(tiles.first()).toContainText("cat.png");
  await expect(tiles.first()).toContainText("Principal");
  await tiles.nth(2).getByRole("button", { name: "Quitar" }).click();
  await expect(tiles).toHaveCount(2);
  // The input holds exactly what the page shows
  expect(await page.locator("#fotos").evaluate((i: HTMLInputElement) => i.files!.length)).toBe(2);

  await page.fill('input[name="name"]', "Con Guías");
  await page.selectOption('select[name="species"]', "felino");
  await page.selectOption("#municipality", { label: "Medellín" });
  await page.locator("form[data-upload-form] button[type=submit]").click();
  await expect(page).toHaveURL(/\/panel$/);
  expect(animalIdByName("Con Guías")).toBeGreaterThan(0);
  expect(consoleErrors.filter((t) => !/turnstile|cloudflare/i.test(t))).toEqual([]);
  await context.close();
});

test("the logo form shows its own guide and the description counter", async ({ browser }) => {
  const context = await browser.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  const page = await context.newPage();
  const known = (await mailsTo(ORG.email)).map((m) => m.ID);
  await page.goto("/panel/acceso");
  await page.fill('input[name="email"]', ORG.email);
  await page.locator("form button[type=submit]").first().click();
  const mail = await waitForMail(ORG.email, /Enlace de acceso/, 8000, known);
  await page.goto(new URL(mail.Text.match(/https?:\/\/\S+\/panel\/entrar\/\S+/)![0]).pathname);
  await page.locator("form button[type=submit]").first().click();
  await page.goto("/panel/perfil");
  await expect(page.locator("#logo-guide")).toContainText("512 × 512");
  await page.fill("#description", "Hola");
  await expect(page.locator('[data-counter-for="description"]')).toContainText("4 de 1000");
  await context.close();
});
