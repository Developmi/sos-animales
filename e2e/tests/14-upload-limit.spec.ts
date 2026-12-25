import { execFileSync } from "node:child_process";
import path from "node:path";
import { test, expect } from "@playwright/test";
import { clearLimits, resetState } from "../helpers";

// A panel form takes up to 5 photos of 5 MiB each, about 26 MB in one request: the proxy must let it through
// and answer a bigger body with a quick 413.
const COMPOSE = ["compose", "-f", path.join(__dirname, "..", "compose.proxy.yml")];
const NET = "sos_e2e_proxy_net";
const docker = (...args: string[]) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

/** Status code and seconds taken by a POST of `bytes` bytes through the proxy. */
function post(bytes: number, url: string, ...extra: string[]): { code: string; seconds: number } {
  const script = `head -c ${bytes} /dev/zero | curl -s -o /dev/null --max-time 20 -w '%{http_code} %{time_total}' -X POST ` +
    `-H 'Content-Type: multipart/form-data; boundary=X' ${extra.join(" ")} --data-binary @- ${url} || true`;
  const [code, seconds] = docker("run", "--rm", "--network", NET, "--entrypoint", "sh", "sos-animales-proxy:e2e", "-c", script).trim().split(" ");
  return { code, seconds: Number(seconds) };
}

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

test("a body of about 26 MB (5 photos of 5 MiB) is not refused on the photo routes", () => {
  const { code } = post(26_300_000, "http://proxy/panel/animales");
  expect(code).not.toBe("413");
  expect(code).not.toBe("000");
});

test("a body of about 30 MB gets a quick 413 when its size is declared", () => {
  const { code, seconds } = post(30_000_000, "http://proxy/panel/animales");
  expect(code).toBe("413");
  expect(seconds).toBeLessThan(2);
});

test("a chunked body of about 30 MB is cut off quickly and never accepted", () => {
  // Without a declared size Caddy only notices at the limit; the upstream may already have answered with an error.
  const { code, seconds } = post(30_000_000, "http://proxy/panel/animales", "-H", "'Transfer-Encoding: chunked'");
  expect(code).toMatch(/^[45]/);
  expect(seconds).toBeLessThan(2);
});

test("outside the photo routes a form body is limited to 256 KiB", () => {
  expect(post(300_000, "http://proxy/auth/login").code).toBe("413");
  expect(post(200_000, "http://proxy/auth/login").code).not.toBe("413");
});
