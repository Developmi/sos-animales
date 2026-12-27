import { test, expect, APIRequestContext, request as pwRequest } from "@playwright/test";

// Read-only checks of a deployed server (see playwright.staging.config.ts).
const BASE = process.env.E2E_BASE_URL ?? "";
const MEDIA = process.env.E2E_MEDIA_ORIGIN ?? "";
const HTTP_BASE = process.env.E2E_HTTP_BASE ?? ""; // optional: the same host over plain http
const ALLOW_HTTP = process.env.E2E_ALLOW_HTTP === "1"; // only for trying the spec on a laptop
const EDGE = process.env.E2E_EDGE !== "0"; // set 0 when no proxy or CDN sits in front

const PUBLIC_PAGES = [
  "/", "/acerca", "/animals/", "/sterilization/search", "/sources/", "/sources/register",
  "/datos", "/legal/privacy", "/legal/terms", "/legal/cookies", "/legal/data-processing",
];
// Turnstile's published test keys; a real widget key never matches these.
const TURNSTILE_TEST_KEYS = [
  "1x00000000000000000000AA", "2x00000000000000000000AB", "3x00000000000000000000FF",
  "1x00000000000000000000BB", "2x00000000000000000000BB", "3x00000000000000000000FF",
];

let api: APIRequestContext;

/** Behind a CDN the server header is the CDN's name; what must never show is a software name or version. */
function expectNoSoftwareBanner(h: Record<string, string>) {
  expect(h["x-powered-by"]).toBeUndefined();
  const server = h["server"];
  if (server !== undefined) {
    expect(server, "server header").toMatch(/^cloudflare$/i);
    expect(server).not.toMatch(/\d|caddy|uvicorn|nginx|apache|python/i);
  }
  expect(h["via"] ?? "", "via header").not.toMatch(/\d+\.\d+\.\d+|uvicorn|python/i);
}

test.beforeAll(async () => {
  expect(MEDIA || !EDGE, "set E2E_MEDIA_ORIGIN to the public photo origin").toBeTruthy();
  if (!ALLOW_HTTP) expect(BASE.startsWith("https://"), "E2E_BASE_URL must be https").toBe(true);
  api = await pwRequest.newContext({ baseURL: BASE, maxRedirects: 0 });
});
test.afterAll(async () => { await api.dispose(); });

test("health endpoints answer from the inside", async () => {
  expect((await api.get("/health/live")).status()).toBe(200);
  const ready = await api.get("/health/ready");
  expect(ready.status()).toBe(200);
  expect((await ready.json()).status).toBe("ready");
});

for (const path of PUBLIC_PAGES) {
  test(`public page ${path} renders in Spanish`, async () => {
    const res = await api.get(path);
    expect(res.status()).toBe(200);
    expect(res.headers()["content-type"]).toContain("text/html");
    const html = await res.text();
    expect(html).toContain('<html lang="es">');
    expect(html).not.toContain("Traceback");
    expect(html).not.toContain("localhost:8000");
  });
}

test("unknown paths get the custom 404 and no stack details", async () => {
  const res = await api.get("/no-such-page-smoke");
  expect(res.status()).toBe(404);
  expect(await res.text()).toContain("Página no encontrada");
});

test("share metadata points at this site, not at a placeholder", async () => {
  const html = await (await api.get("/acerca")).text();
  const url = html.match(/property="og:url" content="([^"]+)"/)?.[1] ?? "";
  expect(new URL(url).origin).toBe(new URL(BASE).origin);
  expect(url).toMatch(/\/acerca$/);
  const home = await (await api.get("/")).text();
  expect(home).toMatch(/property="og:title"/);
});

test("the form widget uses a real Turnstile key", async () => {
  const html = await (await api.get("/sources/register")).text();
  const key = html.match(/data-sitekey="([^"]*)"/)?.[1] ?? "";
  expect(key).not.toBe("");
  expect(TURNSTILE_TEST_KEYS).not.toContain(key);
  expect(key).toMatch(/^0x/);
});

test("security headers and CSP are the production ones", async () => {
  test.skip(!EDGE, "no edge in front");
  const h = (await api.get("/")).headers();
  expect(h["strict-transport-security"]).toContain("max-age=31536000");
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(h["x-frame-options"]).toBe("DENY");
  expectNoSoftwareBanner(h);
  const csp = h["content-security-policy"] ?? "";
  const part = (name: string) => csp.split(";").map((s) => s.trim()).find((s) => s.startsWith(name)) ?? "";
  expect(part("img-src")).toContain(MEDIA);
  expect(part("script-src")).toContain("https://challenges.cloudflare.com");
  expect(part("frame-src")).toContain("https://challenges.cloudflare.com");
  expect(part("object-src")).toBe("object-src 'none'");
  expect(part("frame-ancestors")).toBe("frame-ancestors 'none'");
  expect(csp).not.toContain("unsafe-eval");
});

test("token pages keep a restrictive referrer policy", async () => {
  test.skip(!EDGE, "no edge in front");
  // Panel pages use same-origin, not no-referrer: with no-referrer a browser posts "Origin: null"
  // from them and the same-site check on /panel POSTs would refuse every form.
  const expected: Record<string, RegExp> = {
    "/panel/entrar/not-a-real-token": /^same-origin$/,
    "/panel/renovar/not-a-real-token": /^same-origin$/,
    "/sources/confirm/not-a-real-token": /^no-referrer$/,
    "/reportes/not-a-real-token": /^no-referrer$/,
  };
  for (const [path, policy] of Object.entries(expected)) {
    const res = await api.get(path);
    expect(res.headers()["referrer-policy"] ?? "", path).toMatch(policy);
  }
});

test("internal and sensitive paths are not reachable from outside", async () => {
  expect((await api.get("/metrics")).status()).not.toBe(200);
  for (const path of ["/.env", "/.git/config", "/backup.sql", "/server.conf"]) {
    expect((await api.get(path)).status(), path).toBeGreaterThanOrEqual(400);
  }
  const admin = await api.get("/admin/");
  expect([301, 302, 303, 307, 401, 403, 404]).toContain(admin.status());
});

test("the interactive API documentation is not published", async () => {
  for (const path of ["/docs", "/redoc", "/openapi.json"]) {
    expect((await api.get(path)).status(), path).toBeGreaterThanOrEqual(400);
  }
});

test("plain http is sent to https", async () => {
  test.skip(!HTTP_BASE, "set E2E_HTTP_BASE to check the redirect");
  const plain = await pwRequest.newContext({ baseURL: HTTP_BASE, maxRedirects: 0 });
  const res = await plain.get("/");
  await plain.dispose();
  expect([301, 302, 307, 308]).toContain(res.status());
  expect(res.headers()["location"] ?? "").toMatch(/^https:\/\//);
});

test("a published photo is served from the media origin", async () => {
  const list = await (await api.get("/animals/list")).text();
  const photo = list.match(/src="(https?:\/\/[^"]+\.(?:webp|jpe?g|png))"/)?.[1];
  test.skip(!photo, "no published animal with a photo yet");
  expect(new URL(photo!).origin).toBe(new URL(MEDIA).origin);
  const res = await (await pwRequest.newContext()).get(photo!);
  expect(res.status()).toBe(200);
  expect(res.headers()["content-type"]).toMatch(/image\//);
});
