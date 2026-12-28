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
pnpm install --frozen-lockfile
pnpm exec playwright test --trace off
pnpm exec playwright test tests/05-community.spec.ts   # one flow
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

## Production-like suite

`make e2e-prodlike` (needs Docker, not run in CI) brings up an ephemeral stack with `APP_ENV=production`: the built app and the real proxy image (caddy-waf pinned by digest) behind a TLS front on `https://sos.e2e.test`, Postgres, Valkey, an S3 stand-in for R2 (RustFS, public media host `media.sos.e2e.test`), Mailpit and a Turnstile `siteverify` stub (synthetic non-zero keys, because production refuses Cloudflare's test keys). It runs the specs in `prodlike/` on one worker and tears everything down at the end (`down -v`).

```sh
make e2e-prodlike                 # headless
E2E_HEADED=1 make e2e-prodlike    # shows the browser (needs a display)
```

Videos, traces of failures and the JSON report go to `e2e/prodlike-results/` (ignored by git); set `E2E_OUT_DIR` to write them elsewhere.

1. `01-visitor` — public pages, security headers, CSP, https links, mobile viewport
2. `02-foundation` — registration, confirmation mail, approval, magic link, real photo upload to S3 and delivery from the media host
3. `03-admin` — admin login, rejection, moderation, login rate limit
4. `04-community-and-limits` — per-network votes through TLS and proxy, spoofed headers, refused Turnstile, edge limits
5. `05-outages` — S3, Valkey, database and mail down and back without restarting the app
6. `06-seed-safety` — migrations and seed over real data never delete or change it
7. `07-visitor-journeys` — filters, profile, campaigns, 404, phone viewports
8. `08-upload-guides` — guided upload through the proxy and the production CSP

The simulation cannot cover: real Turnstile, real mail delivery (Resend, SPF/DKIM/DMARC), real R2 with its custom domain, Cloudflare (Full strict, Origin Pull, real headers and visitor IP), arm64 and real performance.

## Read-only pass over a live site

`staging/smoke.spec.ts` (`playwright.staging.config.ts`) and `staging/prod-readonly.spec.ts` (`playwright.prod.config.ts`) only issue GET requests: they submit no form, do not try to get past Turnstile and send no load. The browser pass waits `E2E_PAUSE_MS` (default 1500) between pages so it does not trip the WAF or the rate limits of the machine running it.

```sh
cd e2e
E2E_BASE_URL=https://example.org E2E_MEDIA_ORIGIN=https://media.example.org \
  pnpm exec playwright test -c playwright.prod.config.ts      # E2E_HEADED=1 shows the browser
```

It checks the public pages on desktop and a phone (console, CSP and network errors, `http://` references, overflow), Turnstile rendering, internal links, security headers and CSP, crawler files, http to https and www to the apex host, and the media origin. Videos, traces of failures and `report.json` go to `E2E_OUT` (default `e2e/prod-results`, ignored by git). Behind Cloudflare the `server` header is `cloudflare`; the specs accept that and reject any software name or version. Panel token pages answer `Referrer-Policy: same-origin` on purpose: with `no-referrer` browsers post `Origin: null` and the same-site check would refuse the panel forms.

## Not covered yet

Real Turnstile widget behaviour, real R2/Resend, WhatsApp link previews, real iOS Safari, production (`APP_ENV=production`) startup.
