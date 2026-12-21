import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  BASE, adminSession, animalIdByName, clearLimits, createAnimal, createCampaign, housekeeping, linkIn,
  mailCount, originHeader, panelLogin, postForm, resetState, sql, verifiedOrg, waitForMail,
} from "../helpers";

const ORG = { name: "Refugio Comunitario", email: "comunidad@sos-e2e.com" };
let org: APIRequestContext, admin: APIRequestContext;
let animal = 0;
const from = (ip: string) => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": ip } });

async function report(c: APIRequestContext, kind: string, target: { animal_id?: number; campaign_id?: number } = { animal_id: animal }) {
  const res = await postForm(c, "/community/update", {
    update_type: kind, accept_terms: "true",
    ...Object.fromEntries(Object.entries(target).map(([k, v]) => [k, String(v)])),
  });
  return res;
}
const vote = (c: APIRequestContext, id: number) => postForm(c, `/community/${id}/vote`, {});
const latestReport = () => Number(sql("SELECT max(id) FROM community_updates"));
const row = (id: number) => sql(`SELECT status || '|' || votes FROM community_updates WHERE id=${id}`);

test.beforeAll(async () => {
  await resetState();
  org = await from("10.9.0.5");
  admin = await from("10.9.0.6");
  await adminSession(admin);
  await verifiedOrg(org, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Reportado" });
  animal = animalIdByName("Reportado");
});
test.afterAll(async () => { await org.dispose(); await admin.dispose(); });
test.beforeEach(() => clearLimits());

test("a report counts its author as the first vote; the same report from the same case is rate limited", async () => {
  const a = await from("10.20.1.5");
  expect((await report(a, "adopted")).status()).toBe(200);
  const id = latestReport();
  expect(row(id)).toBe("pending|1");
  const again = await report(a, "adopted");
  expect(again.status()).toBe(429);
  await a.dispose();
});

test("one vote per /24 and per browser; the threshold only flags and the record does not change", async () => {
  const id = latestReport();
  // same /24 as the author, other host, other browser
  const sameNet = await from("10.20.1.77");
  const dup = await vote(sameNet, id);
  expect(await dup.text()).toContain("Ya registraste tu voto");
  expect(row(id)).toBe("pending|1");
  await sameNet.dispose();

  // a second network
  const n2 = await from("10.20.2.5");
  expect(await (await vote(n2, id)).text()).toContain("Voto registrado");
  expect(row(id)).toBe("pending|2");
  // same browser (cookie), different network: still one
  const n3 = await from("10.20.3.5");
  const jar = await n2.storageState();
  const sameBrowser = await pwRequest.newContext({
    baseURL: BASE, storageState: jar, extraHTTPHeaders: { "x-forwarded-for": "10.20.3.5" },
  });
  expect(await (await vote(sameBrowser, id)).text()).toContain("Ya registraste tu voto");
  expect(row(id)).toBe("pending|2");

  const before = sql(`SELECT status FROM animal_profiles WHERE id=${animal}`);
  const mails = await mailCount();
  expect(await (await vote(n3, id)).text()).toContain("Pendiente de confirmación");
  expect(row(id)).toBe("flagged|3");
  // THE ANIMAL IS UNCHANGED: a vote only marks
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${animal}`)).toBe(before);
  // the organization and the admin each get the review link
  const toOrg = await waitForMail(ORG.email, /Reporte pendiente/);
  await waitForMail("admin@sos-e2e.com", /Reporte pendiente/);
  expect(await mailCount()).toBeGreaterThan(mails);
  expect(linkIn(toOrg, "reportes").token.length).toBeGreaterThan(20);
  // further votes after flagging change nothing
  const n4 = await from("10.20.4.5");
  await vote(n4, id);
  expect(row(id)).toBe("flagged|3");
  for (const c of [n2, n3, sameBrowser, n4]) await c.dispose();
});

test("IPv6: addresses in the same /64 are one voter", async () => {
  const a = await from("2001:db8:a:b::1");
  await report(a, "in_treatment", { animal_id: animal });
  const id = latestReport();
  const sameSubnet = await from("2001:db8:a:b::beef");
  expect(await (await vote(sameSubnet, id)).text()).toContain("Ya registraste tu voto");
  const other = await from("2001:db8:a:c::1");
  expect(await (await vote(other, id)).text()).toContain("Voto registrado");
  expect(row(id)).toBe("pending|2");
  for (const c of [a, sameSubnet, other]) await c.dispose();
});

async function flaggedReport(kind: string, base: number) {
  clearLimits();
  const c = await from(`10.${base}.1.5`);
  await report(c, kind);
  const id = latestReport();
  for (const n of [2, 3]) {
    const v = await from(`10.${base}.${n}.5`);
    await vote(v, id);
    await v.dispose();
  }
  expect(row(id)).toBe("flagged|3");
  await c.dispose();
  return id;
}

test("signed link: GET shows and changes nothing; POST confirm applies once", async () => {
  sql(`UPDATE animal_profiles SET status='available' WHERE id=${animal}`);
  sql("DELETE FROM community_votes; DELETE FROM community_updates");
  const mailsBefore = await mailCount();
  const id = await flaggedReport("adopted", 31);
  const mail = await waitForMail(ORG.email, /Reporte pendiente/, 8000);
  void mailsBefore;
  const { path } = linkIn(mail, "reportes");
  const stranger = await from("10.50.0.5");
  const view = await stranger.get(path);
  expect(view.status()).toBe(200);
  expect(await view.text()).toContain("Reportado");
  expect(view.headers()["cache-control"]).toContain("no-store");
  expect(view.headers()["referrer-policy"]).toBe("no-referrer");
  expect(row(id)).toBe("flagged|3");
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${animal}`)).toBe("available");
  // viewing twice does not spend it
  expect((await stranger.get(path)).status()).toBe(200);
  const done = await stranger.post(`${path}/confirmar`);
  expect(done.status()).toBe(200);
  expect(row(id).startsWith("confirmed")).toBe(true);
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${animal}`)).toBe("adopted");
  // the link is spent
  expect((await stranger.post(`${path}/confirmar`)).status()).toBe(410);
  expect((await stranger.post(`${path}/rechazar`)).status()).toBe(410);
  expect((await stranger.get(path)).status()).toBe(410);
  await stranger.dispose();
});

test("signed link: reject leaves the record as it was", async () => {
  sql(`UPDATE animal_profiles SET status='available', adopted_at=NULL WHERE id=${animal}`);
  sql("DELETE FROM community_votes; DELETE FROM community_updates; DELETE FROM signed_tokens");
  await flaggedReport("in_treatment", 41);
  const mail = await waitForMail(ORG.email, /Reporte pendiente/, 8000, (await (await import("../helpers")).mailsTo(ORG.email)).filter((m) => !/Reporte pendiente/.test(m.Subject)).map((m) => m.ID));
  const { path } = linkIn(mail, "reportes");
  const c = await from("10.51.0.5");
  expect((await c.post(`${path}/rechazar`)).status()).toBe(200);
  expect(sql("SELECT status FROM community_updates ORDER BY id DESC LIMIT 1")).toBe("rejected");
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${animal}`)).toBe("available");
  await c.dispose();
});

test("unanswered flags are applied after 72 h (simulated with --now), not before", async () => {
  sql("DELETE FROM community_votes; DELETE FROM community_updates; DELETE FROM signed_tokens");
  const id = await flaggedReport("adopted", 61);
  const flaggedAt = new Date(sql(`SELECT to_char(flagged_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS') FROM community_updates WHERE id=${id}`) + "Z");
  const at = (hours: number) => new Date(flaggedAt.getTime() + hours * 3600_000).toISOString().slice(0, 19);

  const early = housekeeping(["--now", at(71)]);
  expect(early.code).toBe(0);
  expect(early.json.reports_applied).toBe(0);
  expect(row(id)).toBe("flagged|3");

  const dry = housekeeping(["--now", at(73), "--dry-run"]);
  expect(dry.json.reports_applied).toBe(1);
  expect(row(id)).toBe("flagged|3");

  const late = housekeeping(["--now", at(73)]);
  expect(late.code).toBe(0);
  expect(late.json.reports_applied).toBe(1);
  expect(row(id).startsWith("auto_applied")).toBe(true);
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${animal}`)).toBe("adopted");
  await waitForMail(ORG.email, /Reporte aplicado/);

  // idempotent
  expect(housekeeping(["--now", at(74)]).json.reports_applied).toBe(0);
});

test("reports about hidden records are refused", async () => {
  const c = await from("10.70.0.5");
  expect((await report(c, "adopted", { animal_id: 999999 })).status()).toBe(400);
  expect((await postForm(c, "/community/update", { update_type: "bogus", accept_terms: "true", animal_id: String(animal) })).status()).toBe(400);
  expect((await postForm(c, "/community/update", { update_type: "full", accept_terms: "false", animal_id: String(animal) })).status()).toBe(400);
  expect((await vote(c, 999999)).status()).toBe(404);
  void originHeader; void createCampaign;
  await c.dispose();
});
