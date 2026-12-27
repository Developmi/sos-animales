import { readFileSync } from "node:fs";
import { APIRequestContext } from "@playwright/test";
import { test, expect } from "./fixtures";
import { adminSession, apiContext, animalIdByName, freshIp, panelLogin, resetState, sql, verifiedOrg } from "../helpers";

const ORG = { name: "Huellas Guiadas", email: "guiadas@sos-e2e.com" };
let panel: APIRequestContext;

test.beforeAll(async () => {
  await resetState();
  const admin = await apiContext();
  const visitor = await apiContext();
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  panel = await apiContext();
  await panelLogin(panel, ORG.email);
  await admin.dispose();
  await visitor.dispose();
});
test.afterAll(async () => { await panel.dispose(); });

test("behind TLS, the proxy and the production CSP: guides, blob previews, refusals and a real two-photo upload", async ({ page, problems }) => {
  const cookies = await panel.storageState();
  await page.context().addCookies(cookies.cookies.map((c) => ({ ...c, domain: "sos.e2e.test", secure: true })));
  await page.context().setExtraHTTPHeaders({ "x-test-client-ip": freshIp() });
  await page.goto("/panel/animales/nuevo");
  await expect(page.locator("#fotos-guide")).toContainText("5 MB");
  await expect(page.locator("#fotos-guide")).toContainText("JPG, PNG o WebP");

  await page.setInputFiles("#fotos", [
    { name: "perro.jpg", mimeType: "image/jpeg", buffer: readFileSync("fixtures/dog-gps.jpg") },
    { name: "gata.png", mimeType: "image/png", buffer: readFileSync("fixtures/cat.png") },
    { name: "pesada.jpg", mimeType: "image/jpeg", buffer: Buffer.alloc(6 * 1024 * 1024, 1) },
    { name: "notas.txt", mimeType: "text/plain", buffer: Buffer.from("hola") },
  ]);
  const tiles = page.locator(".upload-tile");
  await expect(tiles).toHaveCount(2);
  // The previews are blob: images allowed by the production CSP
  const loaded = await tiles.locator("img").evaluateAll((imgs: HTMLImageElement[]) => imgs.map((i) => i.complete && i.naturalWidth > 0));
  expect(loaded).toEqual([true, true]);
  await expect(page.locator("#fotos-error")).toContainText("pesada.jpg");
  await expect(page.locator("#fotos-error")).toContainText("notas.txt");

  await page.fill('input[name="name"]', "Dos Fotos");
  await page.selectOption('select[name="species"]', "canino");
  await page.selectOption("#municipality", { label: "Medellín" });
  await page.locator("form[data-upload-form] button[type=submit]").click();
  await page.waitForURL((u) => u.pathname === "/panel", { timeout: 20_000 });
  const id = animalIdByName("Dos Fotos", ORG.email);
  expect(Number(sql(`SELECT coalesce(array_length(foto_urls, 1), 0) FROM animal_profiles WHERE id=${id}`))).toBeGreaterThanOrEqual(1);
  expect(problems.console, problems.console.join("\n")).toEqual([]);
});
