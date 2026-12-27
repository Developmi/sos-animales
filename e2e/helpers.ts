import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { APIRequestContext, APIResponse, expect, request as pwRequest } from "@playwright/test";

export const ROOT = path.resolve(__dirname, "..");
export const BASE = process.env.E2E_BASE_URL ?? "http://localhost:8100";
/** What the app calls itself (Origin checks, links in mail); differs from BASE when the tests reach it by address. */
export const PUBLIC_ORIGIN = process.env.E2E_PUBLIC_ORIGIN ?? BASE;
export const HOST_HEADER: Record<string, string> = process.env.E2E_HOST ? { host: process.env.E2E_HOST } : {};
const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:8025";
const DB_CONTAINER = process.env.E2E_DB_CONTAINER ?? "sos_animales_db";
const DB_NAME = process.env.E2E_DB_NAME ?? "sos_e2e";
const VALKEY_CONTAINER = process.env.E2E_VALKEY_CONTAINER ?? "sos_animales_valkey";
const VALKEY_DB = process.env.E2E_VALKEY_DB ?? "5";
const VALKEY_AUTH = process.env.E2E_VALKEY_PASSWORD ? ["-a", process.env.E2E_VALKEY_PASSWORD, "--no-auth-warning"] : [];
/** Set by the production-like stack (e2e/prodlike): the app runs in a container behind TLS and the proxy. */
export const PRODLIKE = process.env.E2E_PRODLIKE === "1";
export const WEB_CONTAINER = process.env.E2E_WEB_CONTAINER ?? "sos_prodlike_web";
/** Header the tests use to pick the visitor address (the front plays Cloudflare's CF-Connecting-IP). */
export const IP_HEADER = process.env.E2E_IP_HEADER ?? "x-forwarded-for";
export const DUMMY_TURNSTILE = process.env.E2E_TURNSTILE_TOKEN ?? "XXXX.DUMMY.TOKEN.XXXX";
export const ADMIN_PASSWORD = "e2e-admin-password";

/** Values of env.e2e, so the CLI and the HMAC helpers see what the app sees. */
export const appEnv: Record<string, string> = Object.fromEntries(
  readFileSync(process.env.E2E_ENV_FILE ?? path.join(__dirname, "env.e2e"), "utf8")
    .split("\n")
    .filter((l) => l.includes("=") && !l.startsWith("#"))
    .map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]),
);

// ── State ──────────────────────────────────────────────────────────────────

export function sql(query: string): string {
  return execFileSync(
    "docker",
    ["exec", DB_CONTAINER, "psql", "-U", "user", "-d", DB_NAME, "-tA", "-c", query],
    { encoding: "utf8" },
  ).trim();
}

const DATA_TABLES = [
  "sources", "animal_profiles", "campaigns", "fixed_points", "community_updates",
  "community_votes", "signed_tokens", "panel_audit", "demand_daily",
  "verification_requests", "visits", "checklist_results",
];

/** Forget every rate-limit counter. */
export function clearLimits(): void {
  execFileSync("docker", ["exec", VALKEY_CONTAINER, "valkey-cli", ...VALKEY_AUTH, "-n", VALKEY_DB, "FLUSHDB"]);
}

export async function resetState(): Promise<void> {
  sql(`TRUNCATE ${DATA_TABLES.join(", ")} RESTART IDENTITY CASCADE`);
  clearLimits();
  await clearMail();
}

let ipCounter = 10;
/** A fresh client address per call, so rate limits and per-network votes stay apart. */
export function freshIp(): string {
  ipCounter += 1;
  return `10.${(ipCounter >> 8) & 255}.${ipCounter & 255}.5`;
}

// ── Mail ───────────────────────────────────────────────────────────────────

export interface Mail { ID: string; Subject: string; To: string[]; Text: string }

export async function clearMail(): Promise<void> {
  await fetch(`${MAILPIT}/api/v1/messages`, { method: "DELETE" });
}

export async function mailsTo(to: string): Promise<Mail[]> {
  const res = await fetch(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:${to}`)}`);
  const { messages } = (await res.json()) as { messages: { ID: string }[] };
  return Promise.all(
    messages.map(async (m) => {
      const full = await (await fetch(`${MAILPIT}/api/v1/message/${m.ID}`)).json();
      return {
        ID: m.ID,
        Subject: full.Subject,
        To: full.To.map((a: { Address: string }) => a.Address),
        Text: full.Text,
      };
    }),
  );
}

/** Wait for the first mail to `to` whose subject matches (background tasks send after the response). */
export async function waitForMail(to: string, subject: RegExp = /./, ms = 8000, exclude: string[] = []): Promise<Mail> {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const found = (await mailsTo(to)).find((m) => subject.test(m.Subject) && !exclude.includes(m.ID));
    if (found) return found;
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`No mail to ${to} matching ${subject} within ${ms} ms`);
}

export async function mailCount(): Promise<number> {
  const res = await (await fetch(`${MAILPIT}/api/v1/messages?limit=1`)).json();
  return res.total as number;
}

export function linkIn(mail: Mail, segment: string): { url: string; path: string; token: string } {
  const match = mail.Text.match(new RegExp(`https?://[^\\s]*/${segment}/([^\\s/]+)`));
  if (!match) throw new Error(`No ${segment} link in mail "${mail.Subject}":\n${mail.Text}`);
  const url = new URL(match[0]);
  return { url: match[0], path: url.pathname, token: match[1] };
}

// ── App requests ───────────────────────────────────────────────────────────

export const originHeader = { origin: PUBLIC_ORIGIN };

/** An API client with its own visitor address. */
export async function apiContext(ip: string = freshIp()): Promise<APIRequestContext> {
  return pwRequest.newContext({
    baseURL: BASE,
    ignoreHTTPSErrors: true,
    extraHTTPHeaders: { [IP_HEADER]: ip, ...HOST_HEADER },
  });
}

export async function postForm(
  request: APIRequestContext,
  url: string,
  form: Record<string, string | boolean | string[]>,
  headers: Record<string, string> = {},
): Promise<APIResponse> {
  return request.post(url, {
    form: { "cf-turnstile-response": DUMMY_TURNSTILE, ...form } as Record<string, string | boolean>,
    headers,
    maxRedirects: 0,
  });
}

export interface OrgInput { name: string; email: string; municipality?: string; department?: string }

export async function registerOrg(request: APIRequestContext, org: OrgInput): Promise<APIResponse> {
  return postForm(request, "/sources/register", {
    name: org.name,
    type: "verified_shelter",
    municipality: org.municipality ?? "Medellín",
    department: org.department ?? "Antioquia",
    contact_email: org.email,
    accept_terms: "true",
  });
}

export async function confirmOrgEmail(request: APIRequestContext, email: string): Promise<void> {
  const mail = await waitForMail(email, /confirm|Confirma/i);
  const { path: p } = linkIn(mail, "sources/confirm");
  expect((await request.get(p)).status()).toBe(200);
  const done = await request.post(p);
  expect(done.status()).toBe(200);
}

export function sourceIdByEmail(email: string): number {
  return Number(sql(`SELECT id FROM sources WHERE contact_email = '${email}'`));
}

export async function adminSession(request: APIRequestContext): Promise<void> {
  const res = await request.post("/auth/login", {
    form: { password: ADMIN_PASSWORD },
    maxRedirects: 0,
  });
  expect(res.status()).toBe(302);
}

export async function verifyOrg(admin: APIRequestContext, id: number): Promise<void> {
  const res = await admin.post(`/admin/sources/${id}/verify`, { headers: originHeader });
  expect(res.status()).toBe(200);
}

/** Registers, confirms by email and verifies as admin; returns the source id. */
export async function verifiedOrg(
  request: APIRequestContext,
  admin: APIRequestContext,
  org: OrgInput,
): Promise<number> {
  expect((await registerOrg(request, org)).status()).toBe(200);
  await confirmOrgEmail(request, org.email);
  const id = sourceIdByEmail(org.email);
  await verifyOrg(admin, id);
  return id;
}

/** Magic-link login; leaves the panel cookie in `request`. */
export async function panelLogin(request: APIRequestContext, email: string): Promise<void> {
  const before = (await mailsTo(email)).map((m) => m.ID);
  const ask = await postForm(request, "/panel/acceso", { email }, originHeader);
  expect(ask.status()).toBe(200);
  const mail = await waitForMail(email, /Enlace de acceso/i, 8000, before);
  const { path: p } = linkIn(mail, "panel/entrar");
  const enter = await request.post(p, { headers: originHeader, maxRedirects: 0 });
  expect(enter.status()).toBe(303);
}

export function photo(name = "dog-gps.jpg", type = "image/jpeg") {
  return { name, mimeType: type, buffer: readFileSync(path.join(__dirname, "fixtures", name)) };
}

export async function createAnimal(
  request: APIRequestContext,
  fields: Record<string, string> = {},
  files = [photo()],
): Promise<APIResponse> {
  const form = new FormData();
  const values = { name: "Firulais", species: "canino", municipality: "Medellín", description: "Amable y juguetón", ...fields };
  for (const [k, v] of Object.entries(values)) form.append(k, v);
  for (const f of files) form.append("fotos", new Blob([f.buffer], { type: f.mimeType }), f.name);
  return request.post("/panel/animales", { headers: originHeader, maxRedirects: 0, multipart: form });
}

export function inDays(days: number): string {
  return new Date(Date.now() + days * 86400_000).toISOString().slice(0, 16);
}

export async function createCampaign(
  request: APIRequestContext,
  fields: Record<string, string> = {},
): Promise<APIResponse> {
  const form = new FormData();
  const values = {
    title: "Jornada de esterilización E2E",
    municipality: "Medellín",
    address: "Calle 10 # 20-30",
    starts_at: inDays(10),
    capacity: "50",
    is_free: "true",
    ...fields,
  };
  for (const [k, v] of Object.entries(values)) form.append(k, v);
  form.append("species", "canino");
  form.append("species", "felino");
  return request.post("/panel/jornadas", { headers: originHeader, maxRedirects: 0, multipart: form });
}

export function animalIdByName(name: string, sourceEmail?: string): number {
  const owner = sourceEmail ? `AND source_id = (SELECT id FROM sources WHERE contact_email='${sourceEmail}')` : "";
  return Number(sql(`SELECT id FROM animal_profiles WHERE name = '${name.replace(/'/g, "''")}' ${owner} ORDER BY id DESC LIMIT 1`));
}

// ── CLI ────────────────────────────────────────────────────────────────────

export function housekeeping(args: string[] = []): { code: number; out: string; json: Record<string, unknown> } {
  try {
    const [cmd, cmdArgs] = PRODLIKE
      ? ["docker", ["exec", WEB_CONTAINER, "python", "-m", "app.cli", "housekeeping", ...args]]
      : ["uv", ["run", "python", "-m", "app.cli", "housekeeping", ...args]];
    const out = execFileSync(cmd as string, cmdArgs as string[], {
      cwd: ROOT,
      env: { ...process.env, ...appEnv },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    const line = out.trim().split("\n").filter((l) => l.startsWith("{")).pop() ?? "{}";
    return { code: 0, out, json: JSON.parse(line) };
  } catch (e) {
    const err = e as { status: number; stdout: string };
    const line = (err.stdout ?? "").trim().split("\n").filter((l) => l.startsWith("{")).pop() ?? "{}";
    return { code: err.status, out: err.stdout ?? "", json: JSON.parse(line) };
  }
}

/** WebP chunk fourCCs, to prove a stored photo carries no EXIF/XMP. */
export function webpChunks(buf: Buffer): string[] | null {
  if (buf.toString("ascii", 0, 4) !== "RIFF" || buf.toString("ascii", 8, 12) !== "WEBP") return null;
  const chunks: string[] = [];
  let off = 12;
  while (off + 8 <= buf.length) {
    chunks.push(buf.toString("ascii", off, off + 4));
    off += 8 + buf.readUInt32LE(off + 4) + (buf.readUInt32LE(off + 4) % 2);
  }
  return chunks;
}
