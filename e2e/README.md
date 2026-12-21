# Local Playwright suite

Runs entirely on this machine. No staging, no infra dependency, nothing leaves the host
except Turnstile's `siteverify` call (Cloudflare test keys; if unreachable, development mode lets the form through).

## What it needs

| Piece | How |
|---|---|
| Postgres + Valkey | `docker compose up -d db valkey` from the repo root (suite uses database `sos_e2e` and Valkey db `5`) |
| Mailpit | `docker compose -f e2e/compose.e2e.yml up -d` (UI <http://127.0.0.1:8025>) |
| Database | `docker exec sos_animales_db psql -U user -d postgres -c "CREATE DATABASE sos_e2e"` once |
| App | started by Playwright through `e2e/run-app.sh` (migrates, seeds, serves on `:8100`), or run it yourself |
| Turnstile | Cloudflare always-pass test keys in `env.e2e` |

All app settings for the test run are in `env.e2e` (test-only values, no secrets).

## Run

```sh
cd e2e
npm install
npx playwright test --trace off
npx playwright test tests/05-community.spec.ts   # one flow
```

Each spec truncates the data tables (not the geography catalog), flushes Valkey db 5 and empties Mailpit,
so specs run in order on one worker. Clients get their own `X-Forwarded-For`, which is how per-network
votes and rate limits are exercised.

## Specs

1. `01-registration` — register, confirm by link, pending and invisible, admin validates/rejects with reason + mails
2. `02-panel-access` — magic link (same answer, single use, expiry, 2 h cookie, Origin, logout revokes, limits)
3. `03-panel-animals` — create/edit/photos (EXIF GPS JPEG becomes metadata-free WebP), renew/adopt/retire, campaigns, isolation between organizations
4. `04-public-discovery` — search, profile, Open Graph absolute URLs, CSV without emails/phones
5. `05-community` — reports, one vote per /24 and /64, threshold only flags, signed review link, 72 h auto-apply with `--now`
6. `06-housekeeping` — CLI: `--dry-run`, expiry notices, expiry, idempotency, `--now`, purge
7. `07-negative` — XSS (HTML and browser), link purpose mix-ups, rate limits, Origin on admin routes (documented as an expected failure)

8. `08-proxy` — the built image behind the production Caddy image (`compose.proxy.yml`, port 80): security headers, CSP, real client IP via `X-Forwarded-For`, spoofing, perimeter
9. `09-turnstile-invalid` — a second app instance with Cloudflare's always-fail secret (needs internet for `siteverify`; skipped otherwise)
10. `10-housekeeping-mail-down` — stops Mailpit, expects exit code 1 and a retry that works
11. `11-mobile` — Pixel 5 viewport: no sideways scroll, controls >= 40 px, touch registration

Tests marked `test.fail` are **known findings**: they assert the correct behaviour and are expected to fail until the app is fixed
(then Playwright flags them as "expected to fail, but passed" so the marker can be removed).

Build the images for spec 8 first: `docker build -t sos-animales:e2e .` and `docker build -t sos-animales-proxy:e2e proxy/`.

## Not covered yet

Real Turnstile widget behaviour, real R2/Resend, WhatsApp link previews, real iOS Safari, production (`APP_ENV=production`) startup.
