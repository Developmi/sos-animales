import { execFileSync } from "node:child_process";
import { test, expect, request as pwRequest } from "@playwright/test";
import {
  BASE, adminSession, clearLimits, createAnimal, freshIp, housekeeping, mailsTo, panelLogin, resetState,
  sql, verifiedOrg, waitForMail,
} from "../helpers";

const MAILPIT = "sos_e2e_mailpit";
const ORG = { name: "Correo Caído", email: "caido@sos-e2e.com" };
const docker = (...a: string[]) => execFileSync("docker", a, { stdio: "ignore" });

async function mailpitUp(): Promise<void> {
  docker("start", MAILPIT);
  for (let i = 0; i < 30; i++) {
    if (await fetch("http://127.0.0.1:8025/api/v1/info").then((r) => r.ok).catch(() => false)) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("Mailpit did not come back");
}

test.beforeAll(async () => {
  await resetState();
  const ctx = (extra = {}) => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp(), ...extra } });
  const [visitor, org, admin] = [await ctx(), await ctx(), await ctx()];
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Aviso Pendiente" });
  sql("UPDATE animal_profiles SET expires_at = now() + interval '3 days' WHERE name='Aviso Pendiente'");
  for (const c of [visitor, org, admin]) await c.dispose();
  clearLimits();
});
test.afterAll(async () => { await mailpitUp().catch(() => undefined); });

test("housekeeping exits non-zero when the mail provider refuses, keeps the notice pending, and succeeds once mail is back", async () => {
  docker("stop", MAILPIT);
  try {
    const down = housekeeping();
    expect(down.code).toBe(1);
    expect(down.json.failed).toEqual(["animals_notified"]);
    // the other steps still ran (one failing step does not stop the rest)
    expect(down.json).toHaveProperty("animals_expired", 0);
    expect(down.json).toHaveProperty("tokens_purged");
    // nothing was marked as sent, so the next run retries
    expect(sql("SELECT renewal_notified_at IS NULL FROM animal_profiles WHERE name='Aviso Pendiente'")).toBe("t");
  } finally {
    await mailpitUp();
  }
  const up = housekeeping();
  expect(up.code).toBe(0);
  expect(up.json).toMatchObject({ animals_notified: 1, failed: [] });
  const mail = await waitForMail(ORG.email, /vence pronto/);
  expect(mail.Text).toContain("/panel/renovar/");
  expect((await mailsTo(ORG.email)).filter((m) => /vence pronto/.test(m.Subject))).toHaveLength(1);
});
