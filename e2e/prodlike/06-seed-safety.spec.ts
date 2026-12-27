import { execFileSync } from "node:child_process";
import path from "node:path";
import { APIRequestContext } from "@playwright/test";
import { test, expect } from "./fixtures";
import { adminSession, apiContext, appEnv, createAnimal, panelLogin, resetState, sql, verifiedOrg } from "../helpers";

const NET = "sos_prodlike_net";
const ORG = { name: "Datos Seguros", email: "seguros@sos-e2e.com" };
const BUSINESS = [
  "sources", "animal_profiles", "campaigns", "fixed_points", "community_updates", "community_votes",
  "signed_tokens", "panel_audit", "demand_daily", "verification_requests", "visits", "checklist_results",
];
const RUN_ENV = path.join(__dirname, ".run", "web.env");

/** Run a shell command in a throwaway container of the production image, on the stack's network. */
function inApp(cmd: string, database = "sos_animales"): { code: number; out: string } {
  const url = appEnv.DATABASE_URL.replace(/\/[^/]+$/, `/${database}`);
  try {
    const out = execFileSync(
      "docker",
      ["run", "--rm", "--network", NET, "--env-file", RUN_ENV, "-e", `DATABASE_URL=${url}`, "--entrypoint", "sh", "sos-animales:e2e", "-c", cmd],
      { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
    );
    return { code: 0, out };
  } catch (e) {
    const err = e as { status: number; stdout: string; stderr: string };
    return { code: err.status, out: `${err.stdout}${err.stderr}` };
  }
}
const q = (database: string, query: string) =>
  execFileSync("docker", ["exec", "sos_prodlike_db", "psql", "-U", "user", "-d", database, "-tA", "-c", query], { encoding: "utf8" }).trim();

test("a fresh production database gets the geographic catalog and not a single business row", () => {
  execFileSync("docker", ["exec", "sos_prodlike_db", "psql", "-U", "user", "-d", "postgres", "-c", "DROP DATABASE IF EXISTS sos_fresh"], { stdio: "ignore" });
  execFileSync("docker", ["exec", "sos_prodlike_db", "psql", "-U", "user", "-d", "postgres", "-c", "CREATE DATABASE sos_fresh"], { stdio: "ignore" });
  const run = inApp("alembic upgrade head && python -m seed", "sos_fresh");
  expect(run.code, run.out).toBe(0);
  expect(q("sos_fresh", "SELECT count(*) FROM departments")).toBe("33");
  expect(q("sos_fresh", "SELECT count(*) FROM municipalities")).toBe("1123");
  const total = BUSINESS.map((t) => `(SELECT count(*) FROM ${t})`).join(" + ");
  expect(q("sos_fresh", `SELECT ${total}`)).toBe("0");
  // no other table carries rows either (users, tokens, settings...), apart from the migration marker
  const tables = q("sos_fresh", "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT IN ('alembic_version','departments','municipalities')").split("\n");
  for (const t of tables) expect(q("sos_fresh", `SELECT count(*) FROM ${t}`), t).toBe("0");
});

test("the demo fixtures refuse to run in production, from the CLI, and write nothing", () => {
  const before = q("sos_fresh", `SELECT ${BUSINESS.map((t) => `(SELECT count(*) FROM ${t})`).join(" + ")}`);
  const demo = inApp("python -m seed --demo", "sos_fresh");
  expect(demo.code).not.toBe(0);
  expect(demo.out).toContain("production");
  expect(q("sos_fresh", `SELECT ${BUSINESS.map((t) => `(SELECT count(*) FROM ${t})`).join(" + ")}`)).toBe(before);
});

test.describe("an update over a database that already holds real data", () => {
  let org: APIRequestContext;
  let snapshot = "";
  const fingerprint = () =>
    [
      ...BUSINESS.map((t) => `${t}=${sql(`SELECT count(*) || ':' || coalesce(md5(string_agg(t::text, '|' ORDER BY t::text)), '') FROM ${t} t`)}`),
      `geo=${sql("SELECT (SELECT count(*) FROM departments) || '/' || (SELECT count(*) FROM municipalities)")}`,
    ].join("\n");

  test.beforeAll(async () => {
    await resetState();
    sql("DELETE FROM municipalities WHERE id=99999");
    inApp("python -m seed"); // a repeated run starts from the official catalog
    org = await apiContext();
    const admin = await apiContext();
    await adminSession(admin);
    await verifiedOrg(org, admin, ORG);
    await panelLogin(org, ORG.email);
    expect((await createAnimal(org, { name: "No Me Borres" })).status()).toBe(303);
    await admin.dispose();
  });
  test.afterAll(async () => { await org.dispose(); });

  test("migrate + seed twice change nothing: accounts, animals and photo references survive", async () => {
    snapshot = fingerprint();
    expect(snapshot).toContain("sources=");
    for (let i = 0; i < 2; i++) {
      const run = inApp("alembic upgrade head && python -m seed");
      expect(run.code, run.out).toBe(0);
    }
    expect(fingerprint()).toBe(snapshot);
    const url = sql("SELECT foto_url FROM animal_profiles WHERE name='No Me Borres'");
    const media = await (await import("@playwright/test")).request.newContext({ baseURL: process.env.E2E_BASE_URL, ignoreHTTPSErrors: true, extraHTTPHeaders: { host: "media.sos.e2e.test" } });
    expect((await media.get(new URL(url).pathname)).status()).toBe(200);
    await media.dispose();
  });

  test("a damaged catalog is repaired without deleting anything else", () => {
    sql("DELETE FROM municipalities WHERE id IN (SELECT id FROM municipalities ORDER BY id LIMIT 1)");
    sql("INSERT INTO municipalities (id, name, department_id, created_at) SELECT 99999, 'Municipio local', min(id), now() FROM departments");
    const run = inApp("python -m seed");
    expect(run.code, run.out).toBe(0);
    expect(sql("SELECT count(*) FROM municipalities")).toBe("1124");
    expect(sql("SELECT count(*) FROM municipalities WHERE id=99999")).toBe("1");
    const business = fingerprint().split("\n").filter((l) => !l.startsWith("geo="));
    expect(business).toEqual(snapshot.split("\n").filter((l) => !l.startsWith("geo=")));
  });

  test("the app container itself runs no seed and no migration at start (RUN_SEED=false, RUN_MIGRATIONS=false)", () => {
    const logs = execFileSync("docker", ["logs", "sos_prodlike_web"], { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
    expect(logs).not.toContain("Ensuring Colombian geographic data");
    expect(logs).not.toContain("Applying database migrations");
  });
});
