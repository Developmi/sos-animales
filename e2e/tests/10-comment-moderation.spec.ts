import { test, expect, APIRequestContext } from "@playwright/test";
import { adminSession, animalIdByName, apiContext, clearLimits, createAnimal, housekeeping, mailsTo, originHeader, panelLogin, postForm, resetState, sql, verifiedOrg } from "../helpers";

const ORG = { name: "Fundación Moderada", email: "moderada@sos-e2e.com" };
const ADMIN_MAIL = "admin@sos-e2e.com";
const TEXT_A = "Llamen al 300 123 4567 si lo ven";
const TEXT_B = "Este refugio no cuida bien a los animales";
let admin: APIRequestContext, visitor: APIRequestContext, org: APIRequestContext;
let animalId = 0;

test.beforeAll(async () => {
  await resetState();
  [admin, visitor, org] = [await apiContext(), await apiContext(), await apiContext()];
  await adminSession(admin);
  await verifiedOrg(visitor, admin, ORG);
  await panelLogin(org, ORG.email);
  await createAnimal(org, { name: "Moderada" });
  animalId = animalIdByName("Moderada");
});
test.afterAll(async () => { for (const c of [admin, visitor, org]) await c.dispose(); });
test.beforeEach(() => clearLimits());

async function report(note: string): Promise<number> {
  const ctx = await apiContext();
  const res = await postForm(ctx, "/community/update", { update_type: "wrong_info", note, animal_id: String(animalId), accept_terms: "true" }, originHeader);
  expect(res.status()).toBe(200);
  expect(await res.text()).toContain("cuando la administración lo revise");
  await ctx.dispose();
  return Number(sql("SELECT max(id) FROM community_updates"));
}

test("a comment stays hidden until approved; the queue warns, approves, rejects and discards", async () => {
  const a = await report(TEXT_A);
  const b = await report(TEXT_B);
  const list = async () => (await (await visitor.get(`/community/list?animal_id=${animalId}`)).text());
  let html = await list();
  expect(html).toContain("Comentario en revisión");
  expect(html).not.toContain("4567");
  expect(html).not.toContain("no cuida bien");
  expect(await (await visitor.get(`/animals/${animalId}`)).text()).not.toContain("4567");
  expect(await (await visitor.get("/sitemap.xml")).text()).not.toContain("4567");

  // the organization sees the report at once, without the text
  const panel = await (await org.get("/panel")).text();
  expect(panel).toContain("Comentario pendiente de revisión");
  expect(panel).not.toContain("4567");

  // the queue
  const queue = await (await admin.get("/admin/comentarios")).text();
  expect(queue).toContain("Atención: el texto parece incluir teléfono");
  expect(queue).toContain("<mark");
  expect(queue).toContain("no cuida bien");

  // grouped notice: two comments, one email
  const known = (await mailsTo(ADMIN_MAIL)).filter((m) => /por revisar/.test(m.Subject)).length;
  housekeeping();
  housekeeping();
  const notices = (await mailsTo(ADMIN_MAIL)).filter((m) => /por revisar/.test(m.Subject));
  expect(notices.length).toBe(known + 1);
  expect(notices[0].Text).not.toContain("4567");

  // approve a, reject b
  expect((await admin.post(`/admin/comentarios/${a}/aprobar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect((await admin.post(`/admin/comentarios/${b}/rechazar`, { headers: originHeader, maxRedirects: 0, form: { reason: "difamación" } })).status()).toBe(303);
  html = await list();
  expect(html).toContain("300 123 4567");
  expect(html).toContain("no se publicó");
  expect(html).not.toContain("no cuida bien");
  expect(sql(`SELECT review_reason FROM community_updates WHERE id=${b}`)).toBe("difamación");

  // idempotent: a second decision changes nothing
  await admin.post(`/admin/comentarios/${a}/rechazar`, { headers: originHeader, maxRedirects: 0 });
  expect(sql(`SELECT note_status FROM community_updates WHERE id=${a}`)).toBe("approved");

  // discard a whole report
  const c = await report("Spam spam spam");
  expect((await admin.post(`/admin/comentarios/${c}/descartar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(sql(`SELECT status || '/' || note_status FROM community_updates WHERE id=${c}`)).toBe("rejected/rejected");
  expect(await list()).not.toContain("Spam spam spam");
  expect((await admin.get("/admin/comentarios")).status()).toBe(200);
});

test("the queue and its decisions are closed to everyone but the admin", async () => {
  const anon = await apiContext();
  const res = await anon.get("/admin/comentarios", { maxRedirects: 0 });
  expect([302, 401]).toContain(res.status());
  const post = await anon.post("/admin/comentarios/1/aprobar", { headers: originHeader, maxRedirects: 0 });
  expect([302, 401]).toContain(post.status());
  expect((await admin.post("/admin/comentarios/1/aprobar", { maxRedirects: 0 })).status()).toBe(403);
  await anon.dispose();
});
