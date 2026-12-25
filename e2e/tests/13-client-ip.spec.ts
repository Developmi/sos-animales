import { execFileSync } from "node:child_process";
import path from "node:path";
import { test, expect } from "@playwright/test";
import { clearLimits, resetState } from "../helpers";

// Caddy trusts CF-Connecting-IP only from the "Cloudflare" network 172.28.9.0/24 (e2e/proxy/trusted-test.caddy).
const COMPOSE = ["compose", "-f", path.join(__dirname, "..", "compose.proxy.yml")];
const NET = "sos_e2e_proxy_net";
const CLOUDFLARE = "172.28.9.10";
const OTHER = "172.28.3.10";
const docker = (...args: string[]) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

/** Status codes of a request made from a chosen source address inside the Docker network. */
function codes(from: string, header: string | null, url: string, ...extra: string[]): string[] {
  const h = header ? ["-H", `CF-Connecting-IP: ${header}`] : [];
  return docker("run", "--rm", "--network", NET, "--ip", from, "--entrypoint", "curl", "sos-animales-proxy:e2e",
    "-s", "-o", "/dev/null", "-w", "%{http_code}\n", ...h, ...extra, url).trim().split("\n");
}
const burst = (from: string, header: string, n: number) => codes(from, header, `http://proxy/health/live?n=[1-${n}]`);

test.beforeAll(async () => {
  test.setTimeout(240_000);
  await resetState();
  docker(...COMPOSE, "up", "-d");
  try { docker("network", "connect", "sos_animales_net", "sos_e2e_mailpit"); } catch { /* already connected */ }
  for (let i = 0; i < 40; i++) {
    try { if ((await fetch("http://localhost/health/live")).ok) break; } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  clearLimits();
});
test.afterAll(() => { docker(...COMPOSE, "down"); });

test("two visitors behind the same Cloudflare address get separate rate-limit buckets", async () => {
  const first = burst(CLOUDFLARE, "203.0.113.5", 130);
  expect(first.slice(0, 100).every((c) => c === "200")).toBe(true);
  expect(first).toContain("429");
  // the first visitor is exhausted; a second one through the same Cloudflare address is not
  expect(codes(CLOUDFLARE, "203.0.113.6", "http://proxy/health/live")).toEqual(["200"]);
  expect(codes(CLOUDFLARE, "203.0.113.5", "http://proxy/health/live")).toEqual(["429"]);
});

test("CF-Connecting-IP from an address that is not Cloudflare is ignored", async () => {
  const first = burst(OTHER, "198.51.100.5", 130);
  expect(first).toContain("429");
  // if the forged header were believed, a new value would start a fresh bucket
  expect(codes(OTHER, "198.51.100.77", "http://proxy/health/live")).toEqual(["429"]);
});

test("the visitor address reaches the app: its own per-network limit tells two visitors apart", async () => {
  clearLimits();
  const ask = (ip: string, email: string) => codes(CLOUDFLARE, ip, "http://proxy/panel/acceso", "-X", "POST", "-d", `email=${email}`, "-H", "Origin: http://localhost")[0];
  // distinct addresses, so only the per-network counter can refuse the first visitor
  const first = Array.from({ length: 12 }, (_, i) => ask("192.0.2.10", `net${i}@sos-e2e.com`));
  expect(first).toContain("429");
  expect(ask("198.51.100.20", "other@sos-e2e.com")).toBe("200");
});
