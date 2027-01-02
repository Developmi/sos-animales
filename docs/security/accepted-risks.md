# Accepted risks

Findings that remain after the latest image updates, why they do not apply to our deployment, and when they are reviewed.

## `postgres:18.7-alpine` (third-party image)

- **Image:** `postgres:18.7-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5`
- **Scan:** Trivy, HIGH/CRITICAL, no VEX or ignore file. Identical on linux/amd64 and linux/arm64: 33 findings (31 distinct CVE ids), the same as `postgres:17.12-alpine`.
- **Review date:** 2027-01-19.

### 1. `gosu` built with Go 1.24.6 (30 findings, 1 CRITICAL, 29 HIGH)

- **Package:** `stdlib` of the `/usr/local/bin/gosu` binary shipped in the image (for example CVE-2025-68121). All have fixes in newer Go releases.
- **Why it does not apply:** the image entrypoint only runs `gosu` when it starts as root (`if [ "$(id -u)" = '0' ]`, then `exec gosu postgres ...`). Our `db` service sets `user: "70:70"`, so the process starts as uid 70 and `gosu` never runs.
- **Condition:** the `db` service must keep `user: "70:70"`. If it ran as root, `gosu` would run and this reasoning would no longer hold.

### 2. busybox CVE-2026-124747 (HIGH, 3 findings)

- **Packages:** `busybox`, `busybox-binsh` and `ssl_client`, version 1.38.0-r9. Fixed in Alpine 1.38.0-r12 (r13 is current); the official image has not been rebuilt with it yet.
- **Why it is low exposure:** the database container exposes no shell or network entry point to untrusted input. Its healthcheck uses `pg_isready`, and neither the compose file nor the entrypoint calls the busybox `wget`/`nc` applets.

## `valkey/valkey:9.2.1-alpine` (third-party image)

- **Image:** `valkey/valkey:9.2.1-alpine@sha256:89a978dab433c98ba6dfcd06cb94a8adb57ccc465306d35e4e03bd3ce5083b66`
- **Scan:** Trivy, HIGH/CRITICAL, no VEX or ignore file: 9 findings (3 distinct CVE ids), all HIGH. The previous pin, `valkey:8.0.14-alpine`, scanned clean, so this is a regression accepted only for the busybox package.
- **Review date:** 2027-01-19.

### 3. busybox CVE-2026-124747, CVE-2026-140044 and CVE-2026-38754 (HIGH, 9 findings)

- **Packages:** `busybox`, `busybox-binsh` and `ssl_client`, version 1.37.0-r31. Fixed in Alpine 1.37.0-r35; the official image has not been rebuilt with it yet.
- **Why it is low exposure:** the container runs as `1000:1000` with a read-only root filesystem and no capabilities, exposes no shell or network entry point to untrusted input, and the image contains no `wget` or `nc` applet links. Valkey holds no durable data (rate-limit counters, a geocoding cache and the maintenance flag).
- **Rollout:** deployments stay on `valkey:8.0.14-alpine` until the official image is rebuilt with busybox 1.37.0-r35 or later; only then move to 9.x. The repository pins 9.2.1 for development, tests and CI.

## What to do at the review

1. Pull the newest `postgres:18.x-alpine` and `valkey:9.x-alpine` and re-scan them with Trivy on both architectures, without ignores.
2. If an official image was rebuilt (busybox r12 or later and Go 1.25+ `gosu` for PostgreSQL, busybox r35 or later for Valkey), move its digest in `docker-compose.yml`, `e2e/prodlike/compose.yml` and `.github/workflows/test.yml` and update this document.
3. If findings remain, confirm the `user: "70:70"` condition still holds and renew or drop the acceptance explicitly.

This acceptance covers only the findings listed here.
