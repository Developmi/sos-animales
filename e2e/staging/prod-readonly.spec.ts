import { test, expect, request as pwRequest, Page } from "@playwright/test";

// Read-only browser pass over a live site: GET navigation only, no form is submitted, paced.
const BASE = process.env.E2E_BASE_URL ?? "";
const MEDIA = process.env.E2E_MEDIA_ORIGIN ?? "";
const HOST = new URL(BASE).host;
const PAUSE = Number(process.env.E2E_PAUSE_MS ?? 1500);
const PAGES = ["/", "/acerca", "/animals/", "/sources/", "/sources/register", "/panel/acceso", "/datos",
  "/legal/privacy", "/legal/terms", "/legal/cookies", "/legal/data-processing"];

const pause = () => new Promise((r) => setTimeout(r, PAUSE));

function watch(page: Page) {
  const problems: string[] = [];
  page.on("console", (m) => { if (m.type() === "error" || /Content Security Policy|Refused to/i.test(m.text())) problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("requestfailed", (r) => problems.push(`failed: ${r.url()} ${r.failure()?.errorText}`));
  page.on("response", (r) => { if (r.status() >= 400 && !r.url().includes("tile.openstreetmap")) problems.push(`${r.status()}: ${r.url()}`); });
  return problems;
}

// The Turnstile widget talks to Cloudflare's own hosts and logs from its iframe: not ours to judge
const ours = (problems: string[]) =>
  problems.filter((p) => !/cloudflare\.com|font-size:0|^failed: blob:/.test(p));

test.describe.configure({ mode: "serial" });

for (const [label, viewport] of [["desktop", { width: 1366, height: 800 }], ["phone", { width: 393, height: 851 }]] as const) {
  test(`${label}: every public page renders, with no console, CSP or network errors and https links`, async ({ browser }) => {
    const ctx = await browser.newContext({ viewport, isMobile: label === "phone", hasTouch: label === "phone" });
    const page = await ctx.newPage();
    const problems = watch(page);
    const timings: string[] = [];
    for (const path of PAGES) {
      const started = Date.now();
      const res = await page.goto(path, { waitUntil: "load" });
      const ms = Date.now() - started;
      timings.push(`${path} ${res?.status()} ${ms}ms`);
      expect(res?.status(), path).toBe(200);
      expect(ms, `${path} load time`).toBeLessThan(8000);
      const links = await page.$$eval("a[href], link[href], script[src], img[src]", (els) =>
        els.map((e) => (e.getAttribute("href") ?? e.getAttribute("src")) as string));
      expect(links.filter((l) => l.startsWith("http://")), `${path} has http:// references`).toEqual([]);
      if (label === "phone") {
        expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${path} overflows`).toBeLessThanOrEqual(1);
      }
      await pause();
    }
    test.info().annotations.push({ type: "timings", description: timings.join("; ") });
    expect(ours(problems), ours(problems).join("\n")).toEqual([]);
    await ctx.close();
  });
}

test("Turnstile loads on the registration and panel access forms", async ({ page }) => {
  const problems = watch(page);
  for (const path of ["/sources/register", "/panel/acceso"]) {
    await page.goto(path);
    await expect(page.locator(".cf-turnstile, [data-sitekey]").first()).toBeAttached();
    // The widget mounts in a closed shadow root: its response field proves the script loaded and rendered
    await expect(page.locator('input[name="cf-turnstile-response"]').first()).toBeAttached({ timeout: 20_000 });
    await pause();
  }
  expect(ours(problems), ours(problems).join("\n")).toEqual([]);
});

test("internal links of the home and the catalog do not lead to 404 or 5xx", async ({ page }) => {
  const seen = new Set<string>();
  for (const start of ["/", "/animals/", "/sources/"]) {
    await page.goto(start);
    const hrefs = await page.$$eval("a[href]", (as) => as.map((a) => (a as HTMLAnchorElement).href));
    for (const href of hrefs) {
      const url = new URL(href);
      if (url.host !== HOST || seen.has(url.pathname) || url.pathname.startsWith("/panel/entrar")) continue;
      seen.add(url.pathname);
    }
    await pause();
  }
  const client = await pwRequest.newContext({ baseURL: BASE });
  const bad: string[] = [];
  for (const path of [...seen].slice(0, 40)) {
    const res = await client.get(path);
    if (res.status() >= 400) bad.push(`${res.status()} ${path}`);
    await pause();
  }
  await client.dispose();
  expect(bad).toEqual([]);
});

test("response headers, cookies, redirects and crawler files", async () => {
  const api = await pwRequest.newContext({ baseURL: BASE, maxRedirects: 0 });
  const home = await api.get("/");
  const h = home.headers();
  expect(h["strict-transport-security"]).toContain("max-age=");
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(h["referrer-policy"]).toBeTruthy();
  expect(h["server"] ?? "cloudflare", "only the CDN banner, no version").toBe("cloudflare");
  expect(h["via"] ?? "", "no proxy version").not.toMatch(/\d+\.\d+\.\d+/);
  expect(h["x-powered-by"]).toBeUndefined();
  const csp = h["content-security-policy"] ?? "";
  test.info().annotations.push({ type: "csp", description: csp });
  expect(csp).toContain(`img-src`);
  expect(csp).toContain(new URL(MEDIA).host);
  expect(csp).toContain("challenges.cloudflare.com");
  for (const cookie of (await home.headersArray()).filter((x) => x.name.toLowerCase() === "set-cookie")) {
    expect(cookie.value, cookie.value.split("=")[0]).toMatch(/;\s*secure/i);
    expect(cookie.value).toMatch(/;\s*httponly/i);
    expect(cookie.value).toMatch(/;\s*samesite=/i);
  }
  const robots = await api.get("/robots.txt");
  expect(robots.status()).toBe(200);
  expect(await robots.text()).toContain(`Sitemap: ${BASE.replace(/\/$/, "")}/sitemap.xml`);
  const sitemap = await api.get("/sitemap.xml");
  expect(sitemap.status()).toBe(200);
  expect(await sitemap.text()).toContain(`<loc>${BASE.replace(/\/$/, "")}/</loc>`);
  for (const p of ["/docs", "/redoc", "/openapi.json"]) expect((await api.get(p)).status(), p).toBe(404);
  const plain = await pwRequest.newContext({ baseURL: BASE.replace("https://", "http://"), maxRedirects: 0 });
  const toHttps = await plain.get("/");
  expect([301, 302, 307, 308]).toContain(toHttps.status());
  expect(toHttps.headers()["location"]).toMatch(/^https:\/\//);
  await Promise.all([api.dispose(), plain.dispose()]);
});

test("the media origin: root 404, security headers, and a published photo served as an image", async () => {
  const media = await pwRequest.newContext({ baseURL: MEDIA, maxRedirects: 0 });
  expect((await media.get("/")).status()).toBe(404);
  const site = await pwRequest.newContext({ baseURL: BASE });
  const list = await (await site.get("/animals/list")).text();
  const photo = list.match(/src="(https?:\/\/[^"]+\.(?:webp|jpe?g|png))"/)?.[1];
  if (photo) {
    const res = await media.get(new URL(photo).pathname);
    expect(res.status()).toBe(200);
    expect(res.headers()["content-type"]).toMatch(/^image\//);
    expect(res.headers()["cache-control"]).toContain("max-age");
    expect((await res.body()).length).toBeLessThan(2_000_000);
    expect((await media.get(new URL(photo).pathname.replace(/\/[^/]+$/, "/"))).status()).toBeGreaterThanOrEqual(400);
  } else {
    test.info().annotations.push({ type: "photo", description: "no published animal with a photo yet" });
  }
  await Promise.all([media.dispose(), site.dispose()]);
});

test("www redirects to the apex host and keeps path and query", async () => {
  const www = await pwRequest.newContext({ baseURL: BASE.replace("https://", "https://www."), maxRedirects: 0 });
  const wwwRes = await www.get("/acerca?x=1");
  test.info().annotations.push({ type: "www", description: `${wwwRes.status()} ${wwwRes.headers()["location"] ?? ""}` });
  expect([301, 308]).toContain(wwwRes.status());
  expect(wwwRes.headers()["location"]).toBe(`${BASE.replace(/\/$/, "")}/acerca?x=1`);
  await www.dispose();
});
