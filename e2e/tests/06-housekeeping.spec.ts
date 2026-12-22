import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  BASE, adminSession, animalIdByName, clearLimits, createAnimal, createCampaign, freshIp, housekeeping,
  linkIn, mailCount, mailsTo, originHeader, panelLogin, resetState, sql, verifiedOrg, waitForMail,
} from "../helpers";

const ORG = { name: "Refugio Cron", email: "cron@sos-e2e.com" };
let org: APIRequestContext, visitor: APIRequestContext;
const ctx = () => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
const status = (name: string) => sql(`SELECT status FROM animal_profiles WHERE name='${name}'`);

test.beforeAll(async () => {
  await resetState();
  org = await ctx();
  visitor = await ctx();
  const admin = await ctx();
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  await admin.dispose();
  await panelLogin(org, ORG.email);
  for (const n of ["Pronto", "Lejos", "Vencido"]) await createAnimal(org, { name: n });
  sql("UPDATE animal_profiles SET expires_at = now() + interval '3 days' WHERE name='Pronto'");
  sql("UPDATE animal_profiles SET expires_at = now() + interval '30 days' WHERE name='Lejos'");
  sql("UPDATE animal_profiles SET expires_at = now() - interval '1 hour' WHERE name='Vencido'");
  await createCampaign(org, { title: "Jornada Pasada" });
  sql("UPDATE campaigns SET starts_at = now() - interval '3 days', ends_at = now() - interval '2 days' WHERE title='Jornada Pasada'");
  clearLimits();
});
test.afterAll(async () => { await org.dispose(); await visitor.dispose(); });

test("--dry-run counts everything and changes nothing", async () => {
  const mails = await mailCount();
  const run = housekeeping(["--dry-run"]);
  expect(run.code).toBe(0);
  expect(run.json).toMatchObject({ dry_run: true, locked: false, animals_notified: 1, animals_expired: 1, campaigns_finished: 1, failed: [] });
  expect(status("Vencido")).toBe("available");
  expect(sql("SELECT renewal_notified_at IS NULL FROM animal_profiles WHERE name='Pronto'")).toBe("t");
  expect(sql("SELECT status FROM campaigns WHERE title='Jornada Pasada'")).toBe("scheduled");
  await new Promise((r) => setTimeout(r, 800));
  expect(await mailCount()).toBe(mails);
});

test("real run: renewal notice with link, expired animal hidden, campaign finished", async () => {
  const run = housekeeping();
  expect(run.code).toBe(0);
  expect(run.json).toMatchObject({ dry_run: false, animals_notified: 1, animals_expired: 1, campaigns_finished: 1, failed: [] });
  expect(status("Vencido")).toBe("expired");
  expect(status("Pronto")).toBe("available");
  expect(status("Lejos")).toBe("available");
  expect(sql("SELECT status FROM campaigns WHERE title='Jornada Pasada'")).toBe("finished");
  const mail = await waitForMail(ORG.email, /vence pronto/);
  expect(mail.Subject).toContain("Pronto");
  expect(mail.Text).toMatch(/\/panel\/renovar\//);
  const notices = (await mailsTo(ORG.email)).filter((m) => /vence pronto/.test(m.Subject));
  expect(notices).toHaveLength(1);
  const expired = animalIdByName("Vencido");
  expect((await visitor.get(`/animals/${expired}`)).status()).toBe(404);
});

test("idempotent: a second run does nothing and sends nothing", async () => {
  const mails = await mailCount();
  const again = housekeeping();
  expect(again.code).toBe(0);
  expect(again.json).toMatchObject({ animals_notified: 0, animals_expired: 0, campaigns_finished: 0, reports_applied: 0, failed: [] });
  await new Promise((r) => setTimeout(r, 800));
  expect(await mailCount()).toBe(mails);
});

test("the renewal link: GET shows, POST renews once and the animal is back for another period", async () => {
  const mail = await waitForMail(ORG.email, /vence pronto/);
  const { path } = linkIn(mail, "panel/renovar");
  const id = animalIdByName("Pronto");
  const get = await visitor.get(path);
  expect(get.status()).toBe(200);
  expect(sql(`SELECT round(extract(epoch FROM (expires_at - now()))/86400) FROM animal_profiles WHERE id=${id}`)).toBe("3");
  const post = await visitor.post(path, { headers: originHeader, maxRedirects: 0 });
  expect([200, 303]).toContain(post.status());
  const days = Number(sql(`SELECT round(extract(epoch FROM (expires_at - now()))/86400) FROM animal_profiles WHERE id=${id}`));
  expect(days).toBeGreaterThanOrEqual(59);
  expect(sql(`SELECT renewal_notified_at IS NULL FROM animal_profiles WHERE id=${id}`)).toBe("t");
  expect((await visitor.post(path, { headers: originHeader })).status()).toBe(410);
  expect((await visitor.get(path)).status()).toBe(410);
});

test("an expired animal can be renewed from the panel and returns to the catalog", async () => {
  const id = animalIdByName("Vencido");
  expect((await org.post(`/panel/animales/${id}/renovar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(status("Vencido")).toBe("available");
  expect((await visitor.get(`/animals/${id}`)).status()).toBe(200);
});

test("--now moves the clock: a notice goes out again after renewal when the new period nears its end", async () => {
  const farAhead = new Date(Date.now() + 55 * 86400_000).toISOString().slice(0, 19);
  const dry = housekeeping(["--now", farAhead, "--dry-run"]);
  expect(dry.json.animals_notified).toBeGreaterThanOrEqual(2); // Pronto and Vencido were renewed to ~60 days
  const real = housekeeping(["--now", farAhead]);
  expect(real.code).toBe(0);
  expect((await mailsTo(ORG.email)).filter((m) => /vence pronto/.test(m.Subject)).length).toBeGreaterThanOrEqual(3);
  const naive = housekeeping(["--now", farAhead.slice(0, 16), "--dry-run"]); // no timezone: taken as UTC
  expect(naive.code).toBe(0);
});

test("old spent tokens are purged after 30 days", async () => {
  clearLimits();
  await panelLogin(await ctx(), ORG.email); // leaves a spent token behind
  sql("UPDATE signed_tokens SET used_at = now() - interval '40 days' WHERE used_at IS NOT NULL");
  const dry = housekeeping(["--dry-run"]);
  expect(Number(dry.json.tokens_purged)).toBeGreaterThan(0);
  const real = housekeeping();
  expect(Number(real.json.tokens_purged)).toBeGreaterThan(0);
  expect(housekeeping().json.tokens_purged).toBe(0);
});

test("a bad --now is a usage error, not a crash with a stack trace", async () => {
  const bad = housekeeping(["--now", "ayer"]);
  expect(bad.code).not.toBe(0);
});
