import { execFileSync } from "node:child_process";
import path from "node:path";
import { test, expect } from "@playwright/test";
import { clearLimits, resetState } from "../helpers";

// The WAF must not spend minutes and gigabytes inspecting bodies whose type the app never receives, and it must
// keep inspecting the ones it does receive (urlencoded and multipart forms).
const COMPOSE = ["compose", "-f", path.join(__dirname, "..", "compose.proxy.yml")];
const NET = "sos_e2e_proxy_net";
const docker = (...args: string[]) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

/** Status code and seconds of a POST with the given content type and payload (shell snippet) through the proxy. */
function post(type: string, payload: string, max = 60, url = "http://proxy/health/live"): { code: string; seconds: number } {
  const script = `${payload} | curl -s -o /dev/null --max-time ${max} -w '%{http_code} %{time_total}' -X POST ` +
    `-H '${type}' --data-binary @- ${url} || true`;
  const [code, seconds] = docker("run", "--rm", "--network", NET, "--entrypoint", "sh", "sos-animales-proxy:e2e", "-c", script).trim().split(" ");
  return { code, seconds: Number(seconds) };
}
const auditLog = () => docker("exec", "sos_e2e_proxy_caddy", "sh", "-c", "cat /data/logs/coraza-audit.log 2>/dev/null || true");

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

for (const [name, type, size] of [
  ["octet-stream", "Content-Type: application/octet-stream", 3_000_000],
  ["text/plain", "Content-Type: text/plain", 3_000_000],
  ["JSON", "Content-Type: application/json", 3_000_000],
  ["no Content-Type", "Content-Type:", 3_000_000],
  ["a large urlencoded form", "Content-Type: application/x-www-form-urlencoded", 3_000_000],
] as const) {
  test(`a 3 MB body of type ${name} is refused before the WAF reads it`, () => {
    const { code, seconds } = post(type, `head -c ${size} /dev/zero`, 5);
    expect(["413", "415"]).toContain(code);
    expect(seconds).toBeLessThan(5);
  });
}

test("the sensitive paths are refused without reading the body", () => {
  const { code, seconds } = post("Content-Type: application/octet-stream", "head -c 3000000 /dev/zero", 5, "http://proxy/.env");
  expect(code).toBe("403");
  expect(seconds).toBeLessThan(5);
});

test("a form payload is still inspected: urlencoded and multipart attacks reach the audit log", () => {
  post("Content-Type: application/x-www-form-urlencoded", "printf '%s' 'q=1 UNION SELECT marker_urlenc,2,3 FROM users--'");
  post("Content-Type: multipart/form-data; boundary=X",
    "printf -- '--X\\r\\nContent-Disposition: form-data; name=\"q\"\\r\\n\\r\\n<script>alert(marker_multipart)</script>\\r\\n--X--\\r\\n'");
  const log = auditLog();
  expect(log).toContain("marker_urlenc");
  expect(log).toContain("marker_multipart");
});
