# Runbook: PostgreSQL 17 to 18 and Valkey 8 to 9 upgrade

**Scope:** moving a deployment of this repository from `postgres:17.12-alpine` / `valkey:8.0.14-alpine` to `postgres:18.7-alpine` / `valkey:9.2.1-alpine` (the images pinned in `docker-compose.yml`).
**Downtime:** yes, by design. The rehearsal below took about 7 seconds of dump, restore and `ANALYZE` for a 130 MB database; plan a 15 to 30 minute window for the human steps.

---

> **Valkey rollout:** the repository pins `valkey:9.2.1-alpine`, but deployments stay on `valkey:8.0.14-alpine` until the official image is rebuilt with busybox 1.37.0-r35 or later (see `docs/security/accepted-risks.md`). Until then, keep the Valkey image of your deployment unchanged and skip the Valkey remarks below; the PostgreSQL upgrade does not depend on it.

## 1. Why a dump and restore

- A PostgreSQL 18 server does not open a 17 data directory, and `pg_upgrade` is not available inside the official Alpine images. A logical dump is the supported path for a database this size.
- PostgreSQL 18 images changed the data path: the volume is mounted at `/var/lib/postgresql` and the data lives in `/var/lib/postgresql/18/docker`. The compose file therefore uses a **new volume** (`sos_animales_pgdata18`). The old volume (`sos_animales_pgdata`) is never mounted again by the new compose file, which is what makes the rollback cheap.
- Valkey holds no durable data (no persistence): rate limit counters, the geocoding cache and the maintenance flag. Nothing to migrate, but the maintenance flag is lost on every Valkey restart (see step 4).

## 2. Before the window

1. Rehearse on a copy first (section 7).
2. Confirm the free disk space is at least twice the database size (volume plus dump).
3. Pull the new images so the window does not depend on a registry: `docker compose pull db valkey`.
4. Note the current Alembic revision:
   ```bash
   docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select version_num from alembic_version"
   ```
5. Take a verified backup **of the old server** (kept outside the Docker volume):
   ```bash
   docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > backup-pg17.dump
   docker compose exec -T db pg_restore --list < backup-pg17.dump > /dev/null && echo "dump readable"
   ```
   Also record row counts per table (used for the comparison in step 7):
   ```bash
   docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc \
     "select table_name from information_schema.tables where table_schema='public' order by 1" \
     | while read -r t; do echo "$t=$(docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from \"$t\"" </dev/null)"; done > counts-before.txt
   ```

## 3. Maintenance mode on

```bash
make maintenance-on
```

The flag is stored in Valkey and synchronised to a sentinel file in the web container. Stop the `web` service once the public site answers 503, so nothing writes during the dump:

```bash
docker compose stop web
```

## 4. Dump from 17 (last writer is gone)

Repeat the dump of step 2.5 to a second file (`final-pg17.dump`). This is the file that is restored. Keep both.

## 5. Switch the stack to the new images

1. Stop the old database and leave its volume alone: `docker compose stop db`. **Do not run `docker compose down -v`.**
2. Update the checkout to the release that contains the new compose file, then start only the backing services:
   ```bash
   docker compose up -d --wait db valkey
   ```
   The `db` service starts an empty PostgreSQL 18 server on the new volume `sos_animales_pgdata18`. Valkey restarts empty, so **the maintenance flag is gone**: run `make maintenance-on` again (it writes to the new Valkey; `web` is still stopped, so the command runs on the host) before `web` starts.

## 6. Restore into 18

```bash
docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --exit-on-error < final-pg17.dump
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "ANALYZE"
```

`ANALYZE` matters: statistics are not carried by a dump and the planner is blind until they exist.

## 7. Checks before opening the site

1. Same Alembic revision as in step 2.4.
2. Row counts identical to `counts-before.txt` (same query, diff the files).
3. `docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select version()"` reports 18.7.
4. Start the application (`docker compose up -d web`) with maintenance still on, check `/health` and an admin login.
5. `make maintenance-off`, then browse the public pages and submit one test report.

## 8. Rollback

Decide within the window; the old volume is untouched, so rollback is a configuration change.

- **Nothing new was written on 18** (caught during the checks): stop the stack, check out the previous release (old images and the old `sos_animales_pgdata` volume), `docker compose up -d`, re-enable or disable maintenance mode as needed (Valkey restarts empty again). Rehearsed: the old server still held every row.
- **Data was written on 18 after the site reopened**: dump 18 with its own client and restore it into a 17 database before switching back. Rehearsed: `pg_dump -Fc` from 18 is readable by `pg_restore` 17 for this schema.
  ```bash
  docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > rollback.dump
  ```
  Then start the old release, create an empty database on the 17 server and `pg_restore --no-owner --exit-on-error` into it (or replace the contents of the original one after renaming it).

Rehearsed rollback time: about 4 seconds for the reverse dump and restore.

## 9. After the window

- Keep the old volume `sos_animales_pgdata` and the two dump files **for 7 days**, then remove them: `docker volume rm sos_animales_pgdata` and delete the dumps. Do this only after the site has run a full week on 18 without a rollback.
- Update any external backup job, monitoring or script that references the old data path (`/var/lib/postgresql/data/pgdata`).

## 10. Rehearsal notes (reproducible locally)

Disposable containers only: a 17 server with the old path and hardened settings, the new compose stack (`user: "70:70"`, read-only root filesystem, all capabilities dropped, tmpfs for `/tmp` and `/var/run/postgresql`), `make migrate seed-demo` plus one million padding rows (130 MB). Results: dump 2.1 s, restore 3.8 s, `ANALYZE` 0.6 s, whole dump-to-checked sequence 7.3 s; Alembic revision and every table count identical; `make test` (921 tests) passed against the restored 18 database and Valkey 9.2.1. The hardened container settings work unchanged with the new data path.
