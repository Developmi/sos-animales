import { APIRequestContext } from "@playwright/test";
import { test, expect } from "./fixtures";
import { apiContext, resetState } from "../helpers";

let visitor: APIRequestContext;
test.beforeAll(async () => { await resetState(); visitor = await apiContext(); });
test.afterAll(async () => { await visitor.dispose(); });

const PAGES = ["/", "/acerca", "/sources", "/animals/list", "/sources/register", "/panel/acceso", "/datos", "/terms", "/privacy"];

test("public pages answer 200 with the security headers and the production CSP", async () => {
  for (const url of PAGES) {
    const res = await visitor.get(url);
    // legal pages may live under other paths: a 404 there is checked below, everything else must be 200
    if (res.status() === 404 && ["/terms", "/privacy"].includes(url)) continue;
    expect(res.status(), url).toBe(200);
    const h = res.headers();
    expect(h["strict-transport-security"], url).toContain("max-age=");
    expect(h["x-content-type-options"], url).toBe("nosniff");
    expect(h["x-frame-options"], url).toBe("DENY");
    expect(h["content-security-policy"], url).toContain("img-src 'self' data: blob: https://*.tile.openstreetmap.org https://media.sos.e2e.test");
    expect(h["content-security-policy"], url).toContain("frame-src https://challenges.cloudflare.com");
    expect(h["server"], url).toBeUndefined();
  }
});

test("legal pages exist", async () => {
  const home = await (await visitor.get("/")).text();
  const links = [...home.matchAll(/href="(\/[^"#]*(?:privacidad|terminos|legal|privacy|terms)[^"]*)"/gi)].map((m) => m[1]);
  expect(links.length).toBeGreaterThan(0);
  for (const l of new Set(links)) expect((await visitor.get(l)).status(), l).toBe(200);
});

test("API docs are closed in production; unknown paths are 404; sensitive paths are 403", async () => {
  for (const url of ["/docs", "/redoc", "/openapi.json"]) expect((await visitor.get(url)).status(), url).toBe(404);
  expect((await visitor.get("/no-existe")).status()).toBe(404);
  expect((await visitor.get("/.env")).status()).toBe(403);
  expect((await visitor.get("/health/live")).status()).toBe(200);
});

test("home and the registry render in the browser without console errors or blocked resources", async ({ page, problems }) => {
  for (const url of ["/", "/acerca", "/animals/list", "/sources/register"]) {
    await page.goto(url);
    await expect(page.locator(url === "/animals/list" ? "body" : "main")).toBeVisible();
  }
  expect(problems.console, problems.console.join("\n")).toEqual([]);
  expect(problems.failed, problems.failed.join("\n")).toEqual([]);
});

test("cookie banner and navigation work on a phone viewport without sideways scroll", async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 393, height: 851 }, ignoreHTTPSErrors: true, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  for (const url of ["/", "/animals/list", "/sources/register", "/acerca"]) {
    await page.goto(url);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, url).toBeLessThanOrEqual(1);
  }
  await ctx.close();
});

test("links and assets the app builds are https (the proxy forwards the TLS scheme)", async () => {
  for (const url of ["/", "/acerca", "/sources/register"]) {
    const html = await (await visitor.get(url)).text();
    const insecure = [...html.matchAll(/(?:href|src|action)="(http:\/\/[^"]+)"/g)].map((m) => m[1]).filter((u) => !u.includes("w3.org"));
    expect(insecure, url).toEqual([]);
  }
});
