import { test, expect, request as pwRequest, APIRequestContext } from "@playwright/test";
import {
  BASE, adminSession, animalIdByName, clearLimits, createAnimal, createCampaign, freshIp, inDays,
  originHeader, panelLogin, photo, resetState, sql, verifiedOrg, waitForMail, webpChunks, postForm,
} from "../helpers";

const A = { name: "Fundación Alfa", email: "alfa@sos-e2e.com" };
const B = { name: "Fundación Beta", email: "beta@sos-e2e.com" };
let a: APIRequestContext, b: APIRequestContext, visitor: APIRequestContext, admin: APIRequestContext;
let aId = 0;
const ctx = () => pwRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });

test.beforeAll(async () => {
  await resetState();
  [a, b, visitor, admin] = [await ctx(), await ctx(), await ctx(), await ctx()];
  await adminSession(admin);
  aId = await verifiedOrg(visitor, admin, A);
  await verifiedOrg(visitor, admin, B);
  await panelLogin(a, A.email);
  await panelLogin(b, B.email);
});
test.afterAll(async () => { for (const c of [a, b, visitor, admin]) await c.dispose(); });
test.beforeEach(() => clearLimits());

test("creating an animal with a JPEG that has EXIF GPS: stored as WebP with no metadata", async () => {
  const res = await createAnimal(a, { name: "Firulais" });
  expect(res.status()).toBe(303);
  const id = animalIdByName("Firulais");
  const [url, thumb] = sql(`SELECT foto_url || '|' || coalesce(foto_thumb_url,'') FROM animal_profiles WHERE id=${id}`).split("|");
  expect(url).toMatch(/\.webp$/);
  expect(thumb).toMatch(/\.webp$/);
  for (const u of [url, thumb]) {
    const file = await visitor.get(u);
    expect(file.status()).toBe(200);
    const bytes = await file.body();
    const chunks = webpChunks(bytes);
    expect(chunks, `${u} is not WebP`).not.toBeNull();
    expect(chunks).not.toContain("EXIF");
    expect(chunks).not.toContain("XMP ");
    expect(bytes.includes(Buffer.from("E2E-CAMERA"))).toBe(false);
    expect(bytes.includes(Buffer.from("GPS"))).toBe(false);
  }
  expect(sql(`SELECT count(*) FROM panel_audit WHERE action='animal_created' AND entity_id=${id}`)).toBe("1");
});

test("the new animal is public: list, profile and Open Graph with an absolute image", async () => {
  const id = animalIdByName("Firulais");
  const list = await (await visitor.get("/animals/list")).text();
  expect(list).toContain("Firulais");
  const page = await visitor.get(`/animals/${id}`);
  expect(page.status()).toBe(200);
  const html = await page.text();
  expect(html).toContain("Firulais");
  expect(html).toContain(A.name);
  const og = html.match(/<meta property="og:image" content="([^"]+)"/);
  expect(og, "og:image missing").not.toBeNull();
  expect(og![1]).toMatch(/^https?:\/\//);
  expect(og![1].startsWith(BASE)).toBe(true);
  expect(html).toMatch(/<meta property="og:title" content="[^"]*Firulais/);
  expect((await visitor.get(new URL(og![1]).pathname)).status()).toBe(200);
});

test("rejected uploads: not an image, no photo", async () => {
  const fake = { name: "virus.jpg", mimeType: "image/jpeg", buffer: Buffer.from("GIF89a not really an image") };
  const bad = await createAnimal(a, { name: "Falso" }, [fake]);
  expect(bad.status()).toBe(400);
  const none = await createAnimal(a, { name: "SinFoto" }, []);
  expect(none.status()).toBe(400);
  expect(sql("SELECT count(*) FROM animal_profiles WHERE name IN ('Falso','SinFoto')")).toBe("0");
});

test("a PNG works; a repeated name for the same organization is refused", async () => {
  expect((await createAnimal(a, { name: "Michi", species: "felino" }, [photo("cat.png", "image/png")])).status()).toBe(303);
  const dup = await createAnimal(a, { name: "Michi", species: "felino" }, [photo("cat.png", "image/png")]);
  expect(dup.status()).toBe(400);
  // another organization may reuse it
  expect((await createAnimal(b, { name: "Michi", species: "felino" }, [photo("cat.png", "image/png")])).status()).toBe(303);
});

test("invalid species and a hostile source_url are refused", async () => {
  expect((await createAnimal(a, { name: "Dragon", species: "dragon" })).status()).toBe(400);
  expect((await createAnimal(a, { name: "Js", source_url: "javascript:alert(1)" })).status()).toBe(400);
  expect(sql("SELECT count(*) FROM animal_profiles WHERE name IN ('Dragon','Js')")).toBe("0");
});

test("edit, add a photo, remove a photo (never the last one)", async () => {
  const id = animalIdByName("Firulais");
  const edit = await a.post(`/panel/animales/${id}`, {
    headers: originHeader, maxRedirects: 0,
    form: { name: "Firulais", species: "canino", municipality: "Medellín", description: "Ya vacunado", age_months: "18" },
  });
  expect(edit.status()).toBe(303);
  expect(sql(`SELECT description FROM animal_profiles WHERE id=${id}`)).toBe("Ya vacunado");
  expect(sql(`SELECT age_years FROM animal_profiles WHERE id=${id}`)).toBe("1");

  const form = new FormData();
  const p = photo("cat.png", "image/png");
  form.append("fotos", new Blob([p.buffer], { type: p.mimeType }), p.name);
  const add = await a.post(`/panel/animales/${id}/fotos`, { headers: originHeader, maxRedirects: 0, multipart: form });
  expect(add.status()).toBe(303);
  const extra = sql(`SELECT foto_urls[1] FROM animal_profiles WHERE id=${id}`);
  expect(extra).toMatch(/\.webp$/);

  const remove = await a.post(`/panel/animales/${id}/fotos/quitar`, { headers: originHeader, maxRedirects: 0, form: { url: extra } });
  expect(remove.status()).toBe(303);
  const only = sql(`SELECT foto_url FROM animal_profiles WHERE id=${id}`);
  const last = await a.post(`/panel/animales/${id}/fotos/quitar`, { headers: originHeader, maxRedirects: 0, form: { url: only } });
  expect(last.status()).toBe(400);
});

test("renew: an animal about to expire gets a new period", async () => {
  const id = animalIdByName("Firulais");
  sql(`UPDATE animal_profiles SET expires_at = now() + interval '2 days' WHERE id=${id}`);
  expect((await a.post(`/panel/animales/${id}/renovar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  const days = Number(sql(`SELECT round(extract(epoch FROM (expires_at - now()))/86400) FROM animal_profiles WHERE id=${id}`));
  expect(days).toBeGreaterThanOrEqual(59);
  expect(days).toBeLessThanOrEqual(60);
});

test("retire hides it, 'disponible' puts it back; adopted leaves the available list", async () => {
  const id = animalIdByName("Michi", A.email);
  expect((await a.post(`/panel/animales/${id}/retirar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${id}`)).toBe("inactive");
  expect((await visitor.get(`/animals/${id}`)).status()).toBe(404);
  expect(await (await visitor.get("/animals/list")).text()).not.toContain(`/animals/${id}'`);
  expect((await a.post(`/panel/animales/${id}/disponible`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(sql(`SELECT status FROM animal_profiles WHERE id=${id}`)).toBe("available");
  expect(await (await visitor.get("/animals/list")).text()).toContain(`/animals/${id}'`);
  expect((await visitor.get(`/animals/${id}`)).status()).toBe(200);

  expect((await a.post(`/panel/animales/${id}/adoptado`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(sql(`SELECT status || '|' || (adopted_at IS NOT NULL) FROM animal_profiles WHERE id=${id}`)).toBe("adopted|true");
  expect(await (await visitor.get("/animals/list")).text()).not.toContain(`/animals/${id}'`);
  // adopted animals cannot be re-published by their organization
  expect((await a.post(`/panel/animales/${id}/disponible`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(400);
});

test("campaigns: create, edit, cancel; the admin is told; past dates refused", async () => {
  const res = await createCampaign(a, { title: "Jornada Alfa" });
  expect(res.status()).toBe(303);
  const id = Number(sql("SELECT id FROM campaigns WHERE title='Jornada Alfa'"));
  expect(id).toBeGreaterThan(0);
  await waitForMail("admin@sos-e2e.com", /Nueva jornada/);
  const pub = await visitor.get(`/sterilization/campaigns/${id}`);
  expect(pub.status()).toBe(200);
  expect(await pub.text()).toContain("Jornada Alfa");

  const edit = new FormData();
  for (const [k, v] of Object.entries({ title: "Jornada Alfa II", municipality: "Medellín", address: "Carrera 5 # 6-7", starts_at: inDays(12), is_free: "true" })) edit.append(k, v);
  edit.append("species", "felino");
  expect((await a.post(`/panel/jornadas/${id}`, { headers: originHeader, maxRedirects: 0, multipart: edit })).status()).toBe(303);
  expect(sql(`SELECT title FROM campaigns WHERE id=${id}`)).toBe("Jornada Alfa II");

  expect((await a.post(`/panel/jornadas/${id}/cancelar`, { headers: originHeader, maxRedirects: 0 })).status()).toBe(303);
  expect(sql(`SELECT status FROM campaigns WHERE id=${id}`)).toBe("cancelled");

  const past = await createCampaign(a, { title: "Jornada Vieja", starts_at: "2020-01-01T10:00" });
  expect(past.status()).toBe(400);
  expect((await createCampaign(a, { title: "AB" })).status()).toBe(400);
});

test("an organization cannot touch another one's animals or campaigns", async () => {
  const animal = animalIdByName("Firulais");
  await createCampaign(a, { title: "Jornada Privada" });
  const camp = Number(sql("SELECT id FROM campaigns WHERE title='Jornada Privada'"));
  const before = sql(`SELECT status || description FROM animal_profiles WHERE id=${animal}`);
  const form = { name: "Hackeado", species: "canino", municipality: "Medellín" };
  const attempts = [
    b.get(`/panel/animales/${animal}`),
    b.post(`/panel/animales/${animal}`, { headers: originHeader, maxRedirects: 0, form }),
    b.post(`/panel/animales/${animal}/adoptado`, { headers: originHeader, maxRedirects: 0 }),
    b.post(`/panel/animales/${animal}/retirar`, { headers: originHeader, maxRedirects: 0 }),
    b.post(`/panel/animales/${animal}/renovar`, { headers: originHeader, maxRedirects: 0 }),
    b.post(`/panel/animales/${animal}/disponible`, { headers: originHeader, maxRedirects: 0 }),
    b.post(`/panel/animales/${animal}/fotos/quitar`, { headers: originHeader, maxRedirects: 0, form: { url: "x" } }),
    b.get(`/panel/jornadas/${camp}`),
    b.post(`/panel/jornadas/${camp}`, { headers: originHeader, maxRedirects: 0, form: { title: "Hackeada" } }),
    b.post(`/panel/jornadas/${camp}/cancelar`, { headers: originHeader, maxRedirects: 0 }),
  ];
  for (const r of await Promise.all(attempts)) expect(r.status()).toBe(404);
  expect(sql(`SELECT status || description FROM animal_profiles WHERE id=${animal}`)).toBe(before);
  expect(sql(`SELECT status FROM campaigns WHERE id=${camp}`)).toBe("scheduled");
  expect(sql(`SELECT count(*) FROM animal_profiles WHERE name='Hackeado'`)).toBe("0");
  // B's dashboard shows only B's animals
  const dash = await (await b.get("/panel")).text();
  expect(dash).not.toContain("Firulais");
  expect(dash).not.toContain("Jornada Privada");
  expect(aId).toBeGreaterThan(0);
});

test("browser: publish an animal from the panel form with a photo", async ({ browser }) => {
  const context = await browser.newContext({ baseURL: BASE, extraHTTPHeaders: { "x-forwarded-for": freshIp() } });
  const page = await context.newPage();
  const email = A.email;
  const known = (await (await import("../helpers")).mailsTo(email)).map((m) => m.ID);
  await page.goto("/panel/acceso");
  await page.fill('input[name="email"]', email);
  await page.locator("form button[type=submit]").first().click();
  const mail = await waitForMail(email, /Enlace de acceso/, 8000, known);
  await page.goto(new URL(mail.Text.match(/https?:\/\/\S+\/panel\/entrar\/\S+/)![0]).pathname);
  await page.locator("form button[type=submit]").first().click();
  await page.goto("/panel/animales/nuevo");
  await page.fill('input[name="name"]', "Rocky UI");
  await page.selectOption('select[name="species"]', "canino");
  await page.selectOption("#municipality", { label: "Medellín" });
  await page.fill('textarea[name="description"]', "Publicado desde el navegador");
  await page.setInputFiles('input[name="fotos"]', "fixtures/dog-gps.jpg");
  await page.locator('form[action="/panel/animales"] button[type=submit], form button[type=submit]').last().click();
  await expect(page).toHaveURL(/\/panel$/);
  await expect(page.locator("body")).toContainText("Rocky UI");
  const id = animalIdByName("Rocky UI");
  const html = await (await visitor.get(`/animals/${id}`)).text();
  expect(html).toContain("Publicado desde el navegador");
  await context.close();
  void postForm;
});
