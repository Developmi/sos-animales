import { execFileSync } from "node:child_process";
import path from "node:path";
import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  photo, BASE, adminSession, animalIdByName, clearLimits, createAnimal, freshIp, linkIn, panelLogin,
  postForm, registerOrg, resetState, sql, verifiedOrg, waitForMail, DUMMY_TURNSTILE,
} from "../helpers";

// The built image behind the production Caddy image, on a local network (see compose.proxy.yml).
// Port 80, because the app builds absolute URLs from the Host header and Caddy forwards it without a port
const PROXY = "http://localhost";
const proxyOrigin = { origin: PROXY };
const COMPOSE = ["compose", "-f", path.join(__dirname, "..", "compose.proxy.yml")];
const NET = "sos_e2e_proxy_net";
const docker = (...args: string[]) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

/** A request made from inside the Docker network with a chosen source address. */
function fromAddress(ip: string, ...curlArgs: string[]): string {
  return docker("run", "--rm", "--network", NET, "--ip", ip, "--entrypoint", "curl",
    "sos-animales-proxy:e2e", "-s", "-o", "-", "-w", "\n%{http_code}", ...curlArgs);
}

const ORG = { name: "Tras el Proxy", email: "proxy@sos-e2e.com" };
let direct: APIRequestContext, admin: APIRequestContext, viaProxy: APIRequestContext;
let animal = 0;

test.beforeAll(async () => {
  test.setTimeout(240_000);
  await resetState();
  docker(...COMPOSE, "up", "-d");
  try { docker("network", "connect", "sos_animales_net", "sos_e2e_mailpit"); } catch { /* already connected */ }
  for (let i = 0; i < 40; i++) {
    try { if ((await fetch(`${PROXY}/health/live`)).ok) break; } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  direct = await pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  admin = await pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp(), origin: BASE } });
  viaProxy = await pwRequest.newContext({ baseURL: PROXY });
  await adminSession(admin);
  await verifiedOrg(direct, admin, ORG);
  await panelLogin(direct, ORG.email);
  await createAnimal(direct, { name: "Tras Caddy" });
  animal = animalIdByName("Tras Caddy");
  clearLimits();
});
test.afterAll(async () => {
  for (const c of [direct, admin, viaProxy]) await c?.dispose();
  docker(...COMPOSE, "down");
});

test("security headers reach the browser and nothing leaks about the stack", async () => {
  const res = await viaProxy.get("/");
  expect(res.status()).toBe(200);
  const h = res.headers();
  expect(h["strict-transport-security"]).toContain("max-age=31536000");
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(h["x-frame-options"]).toBe("DENY");
  expect(h["permissions-policy"]).toContain("camera=()");
  expect(h["x-permitted-cross-domain-policies"]).toBe("none");
  expect(h["server"]).toBeUndefined();
  expect(h["x-powered-by"]).toBeUndefined();
  expect(h["content-security-policy"]).toBeTruthy();
});

test("robots.txt and sitemap.xml pass the proxy, the WAF and the CSP, and use the configured host", async () => {
  const robots = await viaProxy.get("/robots.txt");
  expect(robots.status()).toBe(200);
  expect(await robots.text()).toMatch(/Disallow: \/panel[\s\S]*Sitemap: https?:\/\/\S+\/sitemap\.xml/);
  const sitemap = await viaProxy.get("/sitemap.xml");
  expect(sitemap.status()).toBe(200);
  expect(sitemap.headers()["content-type"]).toContain("xml");
  expect(await sitemap.text()).toContain(`/animals/${animal}</loc>`);
});

test("CSP allows Turnstile and the media origin, and nothing else from outside", async () => {
  const csp = (await viaProxy.get("/")).headers()["content-security-policy"];
  const directive = (name: string) => csp.split(";").map((d) => d.trim()).find((d) => d.startsWith(`${name} `)) ?? "";
  expect(directive("script-src")).toContain("https://challenges.cloudflare.com");
  expect(directive("frame-src")).toContain("https://challenges.cloudflare.com");
  expect(directive("img-src")).toContain("https://media.e2e.example");
  expect(directive("default-src")).toBe("default-src 'self'");
  expect(directive("object-src")).toBe("object-src 'none'");
  expect(directive("frame-ancestors")).toBe("frame-ancestors 'none'");
  expect(directive("base-uri")).toBe("base-uri 'self'");
  expect(directive("form-action")).toBe("form-action 'self'");
  expect(csp).not.toMatch(/\*(?!\.tile)/); // no bare wildcards besides the OSM tile hosts
});

test("browser through the proxy: pages render with no CSP violation", async ({ page }) => {
  const violations: string[] = [];
  page.on("console", (m) => { if (/Content Security Policy|Refused to/i.test(m.text())) violations.push(m.text()); });
  for (const p of ["/", "/animals/", `/animals/${animal}`, "/sources/register", "/sterilization/campaigns", "/panel/acceso", "/legal/privacy"]) {
    await page.goto(`${PROXY}${p}`);
    await page.waitForLoadState("load");
    await page.waitForTimeout(500);
  }
  // Turnstile's script and frame are allowed; a blocked OSM/Turnstile host would show up here
  expect(violations.filter((v) => !v.includes("images.unsplash.com"))).toEqual([]);
});

test("the landing page hero image is allowed by the CSP", async ({ page }) => {
  const blocked: string[] = [];
  page.on("console", (m) => { if (/Refused|violates/i.test(m.text())) blocked.push(m.text()); });
  await page.goto(`${PROXY}/`);
  await page.waitForTimeout(800);
  expect(blocked).toEqual([]);
});

test("the real client address reaches the app (one vote per /24, seen from two networks)", async () => {
  // The report's author comes from the host: the bridge gateway, 172.28.0.0/24
  const report = await postForm(viaProxy, "/community/update", { update_type: "adopted", animal_id: String(animal), accept_terms: "true" });
  expect(report.status()).toBe(200);
  const id = Number(sql("SELECT max(id) FROM community_updates"));
  const vote = (ip: string) => fromAddress(ip, "-X", "POST", `http://proxy/community/${id}/vote`, "-d", `cf-turnstile-response=${DUMMY_TURNSTILE}`);
  expect(vote("172.28.1.10")).toContain("Voto registrado");
  expect(sql(`SELECT votes FROM community_updates WHERE id=${id}`)).toBe("2");
  // another host of the same /24 is the same voter
  expect(vote("172.28.1.20")).toContain("Ya registraste tu voto");
  expect(sql(`SELECT votes FROM community_updates WHERE id=${id}`)).toBe("2");
  // a different /24 counts, which proves X-Forwarded-For carries the source and not Caddy's own address
  expect(vote("172.28.2.10")).toContain("Pendiente de confirmación");
  expect(sql(`SELECT status || '|' || votes FROM community_updates WHERE id=${id}`)).toBe("flagged|3");
});

test("the report review page keeps no-referrer after Caddy", async () => {
  const mail = await waitForMail(ORG.email, /Reporte pendiente/, 8000);
  const res = await viaProxy.get(linkIn(mail, "reportes").path);
  expect(res.status()).toBe(200);
  expect(res.headers()["referrer-policy"]).toBe("no-referrer");
});

test("a client-supplied X-Forwarded-For cannot choose its own address", async () => {
  const id = Number(sql("SELECT max(id) FROM community_updates"));
  sql(`UPDATE community_updates SET status='pending', votes=1 WHERE id=${id}`);
  sql(`DELETE FROM community_votes WHERE update_id=${id} AND kind='net'`);
  // Both requests come from 172.28.3.x; forging a different address must not make a second voter
  const a = fromAddress("172.28.3.10", "-X", "POST", `http://proxy/community/${id}/vote`, "-d", `cf-turnstile-response=${DUMMY_TURNSTILE}`, "-H", "X-Forwarded-For: 9.9.9.9");
  const b = fromAddress("172.28.3.11", "-X", "POST", `http://proxy/community/${id}/vote`, "-d", `cf-turnstile-response=${DUMMY_TURNSTILE}`, "-H", "X-Forwarded-For: 8.8.8.8");
  expect(a).toContain("Voto registrado");
  expect(b).toContain("Ya registraste tu voto");
});

test("token pages keep a restrictive Referrer-Policy after Caddy", async () => {
  await registerOrg(viaProxy, { name: "Enlace Referer", email: "referer@sos-e2e.com" });
  const mail = await waitForMail("referer@sos-e2e.com", /Confirma/);
  const link = linkIn(mail, "sources/confirm");
  const res = await viaProxy.get(new URL(link.url).pathname);
  expect(res.status()).toBe(200);
  expect(res.headers()["referrer-policy"]).toBe("no-referrer");
});

test("the access log is a rolling file that expires after 90 days", async () => {
  const adapted = JSON.parse(docker("exec", "sos_e2e_proxy_caddy", "caddy", "adapt", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"));
  const writers: Array<Record<string, unknown>> = [];
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node && typeof node === "object") {
      const obj = node as Record<string, unknown>;
      if (obj.filename === "/data/logs/access.log") writers.push(obj);
      Object.values(obj).forEach(walk);
    }
  };
  walk(adapted);
  expect(writers.length).toBeGreaterThan(0);
  expect(writers[0]).toMatchObject({ roll_keep_days: 90, roll_size_mb: 100, roll_keep: 30 });

  expect((await viaProxy.get("/health/live")).ok()).toBe(true);
  const tail = docker("exec", "sos_e2e_proxy_caddy", "tail", "-n", "1", "/data/logs/access.log");
  expect(JSON.parse(tail)).toMatchObject({ logger: "http.log.access.log0" });
});

test("the perimeter blocks dotfiles and oversized bodies", async () => {
  expect((await viaProxy.get("/.env")).status()).toBe(403);
  expect((await viaProxy.get("/.git/config")).status()).toBe(403);
  const big = await viaProxy.post("/sources/register", {
    multipart: { name: "x", file: { name: "a.bin", mimeType: "application/octet-stream", buffer: Buffer.alloc(28 * 1024 * 1024) } },
  });
  expect(big.status()).toBe(413);
});

test("before any photo exists, /media answers 404 and not 500", async () => {
  const fresh = await viaProxy.get("/media/inexistente.webp");
  expect(fresh.status()).toBe(404);
});

test("a photo uploaded through the proxy is served back with the security headers", async () => {
  const ctx = await pwRequest.newContext({ baseURL: PROXY });
  const known = new Set((await (await import("../helpers")).mailsTo(ORG.email)).map((m) => m.ID));
  expect((await postForm(ctx, "/panel/acceso", { email: ORG.email }, proxyOrigin)).status()).toBe(200);
  const mail = await waitForMail(ORG.email, /Enlace de acceso/, 8000, [...known]);
  expect((await ctx.post(linkIn(mail, "panel/entrar").path, { headers: proxyOrigin, maxRedirects: 0 })).status()).toBe(303);
  const form = new FormData();
  for (const [k, v] of Object.entries({ name: "Foto Caddy", species: "canino", municipality: "Medellín" })) form.append(k, v);
  const jpg = photo();
  form.append("fotos", new Blob([jpg.buffer], { type: jpg.mimeType }), jpg.name);
  expect((await ctx.post("/panel/animales", { headers: proxyOrigin, multipart: form, maxRedirects: 0 })).status()).toBe(303);
  const url = sql("SELECT foto_url FROM animal_profiles WHERE name='Foto Caddy'");
  const res = await viaProxy.get(url);
  expect(res.status()).toBe(200);
  expect(res.headers()["x-content-type-options"]).toBe("nosniff");
  expect((await res.body()).toString("ascii", 8, 12)).toBe("WEBP");
  await ctx.dispose();
});

test("the served photo has an image content type (nosniff makes browsers refuse octet-stream)", async () => {
  const url = sql("SELECT foto_url FROM animal_profiles WHERE name='Foto Caddy'");
  expect((await viaProxy.get(url)).headers()["content-type"]).toContain("image/webp");
});
