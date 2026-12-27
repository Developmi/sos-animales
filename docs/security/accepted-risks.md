# Accepted risks

Findings that remain after the latest image updates, why they do not apply to our deployment, and when they are reviewed.

## `postgres:17.12-alpine` (third-party image)

- **Image:** `postgres:17.12-alpine@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325`
- **Scan:** Trivy, HIGH/CRITICAL, no VEX or ignore file. Identical on linux/amd64 and linux/arm64: 33 findings (31 distinct CVE ids), down from 113 on `postgres:17.4-alpine`.
- **Review date:** 2027-01-19.

### 1. `gosu` built with Go 1.24.6 (30 findings, 1 CRITICAL, 29 HIGH)

- **Package:** `stdlib` of the `/usr/local/bin/gosu` binary shipped in the image (for example CVE-2025-68121). All have fixes in newer Go releases.
- **Why it does not apply:** the image entrypoint only runs `gosu` when it starts as root (`if [ "$(id -u)" = '0' ]`, then `exec gosu postgres ...`). Our `db` service sets `user: "70:70"`, so the process starts as uid 70 and `gosu` never runs.
- **Condition:** the `db` service must keep `user: "70:70"`. If it ran as root, `gosu` would run and this reasoning would no longer hold.

### 2. busybox CVE-2026-124747 (HIGH, 3 findings)

- **Packages:** `busybox`, `busybox-binsh` and `ssl_client`, version 1.38.0-r9. Fixed in Alpine 1.38.0-r12; the official image has not been rebuilt with it yet.
- **Why it is low exposure:** the database container exposes no shell or network entry point to untrusted input. Its healthcheck uses `pg_isready`, and neither the compose file nor the entrypoint calls the busybox `wget`/`nc` applets.

## What to do at the review

1. Pull the newest `postgres:17.x-alpine` and re-scan it with Trivy on both architectures, without ignores.
2. If the official image was rebuilt (busybox r12 or later, Go 1.25+ `gosu`), move the digest in `docker-compose.yml` and `.github/workflows/test.yml` and update this document.
3. If findings remain, confirm the `user: "70:70"` condition still holds and renew or drop the acceptance explicitly.

This acceptance covers only the findings listed here.
