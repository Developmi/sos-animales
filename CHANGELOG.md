# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- PostgreSQL 17.12 → 18.7 and Valkey 8.0.14 → 9.2.1 in the repository (Alpine, pinned by multi-arch index digest) in the production compose file, the prod-like e2e stack and CI. PostgreSQL 18 uses a new data layout, so the compose file mounts a new volume (`sos_animales_pgdata18`) at `/var/lib/postgresql`; existing deployments must follow `docs/runbooks/postgresql-17-to-18-upgrade.md` before pulling this version. Valkey holds no durable data.
- The development-only browser suite in `e2e/` uses pnpm (`pnpm-lock.yaml`) with an exact `@playwright/test` version instead of npm; `make e2e-prodlike` runs it with `pnpm exec`. The production image is unaffected.
- `node_modules` is ignored at the repository root and excluded from the image build context.

## [1.4.1] - 2026-12-27

### Upgrade notes
- In production `SECRET_KEY` and `JWT_SECRET` must be at least 32 characters long, differ from each other and not be the values shipped in `.env.example`; the application refuses to start otherwise.
- Launch addresses: `BASE_URL=https://sosanimales.app`, `FROM_EMAIL=noreply@sosanimales.app` (Resend verifies the domain through DNS records) and `MEDIA_PUBLIC_ORIGIN=https://media.sosanimales.app` (a first-level host of the zone, covered by the Cloudflare Universal SSL certificate).
- Behind Cloudflare the proxy trusts only Cloudflare's published ranges (`proxy/cloudflare-ips.caddy`; refresh the list when Cloudflare changes it) and `TRUSTED_PROXY_IPS` must include the network of the proxy. The origin must be reachable only through Cloudflare or a tunnel; that is part of the deployment.
- In production `/docs`, `/redoc` and `/openapi.json` no longer exist.
- The Caddy access log now rolls by size and expires after 90 days. Caddy cannot rotate the Coraza audit log, so deleting `coraza-audit.log*` after 90 days is an operator task (see `proxy/README.md`); the runtime must also cap the app and Caddy stdout logs.
- Organizations must declare that they are registered by a person of at least 18 years; the registration checkbox now says so.
- `vex/sos-animales-vex.json` is at version 7, with statements for the glibc and krb5 findings of the Debian 12 base image; review them before 2027-01-19.

### Added
- Moderation of visitor comments on community reports: new `note_status` (pending, approved, rejected) and a migration that makes every existing comment pending without deleting anything; an admin queue at `/admin/comentarios` with the reported record, the organization, the reason and the date, warnings for phone numbers, emails, links and ID numbers (highlighted), one-click approve, reject (with an internal reason) or discard the whole report; decisions are idempotent and protected by the admin origin check.
- One grouped email to the administrator about waiting comments, at most one every 30 minutes (housekeeping step `comments_notified`); it never carries the comment text.
- The organization's panel lists the latest reports about its animals and campaigns at once (reason, votes, state); the comment text only shows once approved.
- Admin preview of any organization (any status) at `/admin/sources/{id}/preview`, with a banner, `noindex` and no caching; the "Ver" links open it.
- One shared, styled layout for every transactional email (HTML and plain text, dark mode, no external resources); named sender "SOS Animales" and `Reply-To`; the admin notice carries the organization's data and a button to its preview.
- Photo upload guides in every image field (formats, maximum weight, maximum number, recommended size, tips) read from one module (`app/shared/uploads.py`); with JavaScript, instant previews, refusal reasons, "hacer principal", remove, progress bar with cancel. Without JavaScript the forms work as before.
- Field hints with the real validator limits across the panel forms, and a character counter on long texts.
- A test that fails when a full page does not extend the site layout, and one that fails if the removed badges come back.
- Organization cards in `/sources` show the logo and the organization's own description.
- Real-browser spec for the guided upload (`e2e/tests/09-upload-guides.spec.ts`).
- Read-only browser pass over a live site (`e2e/playwright.prod.config.ts`), and the staging suite accepts the CDN's `server` header while still rejecting software names and versions.
- `/acerca` page explaining what the project is, how it works for people and organizations, what it is not and who is behind it, linked from the menu, the home page and the footer, with share metadata.
- Minimum age: the registration checkbox and the terms and privacy texts state that organizations are registered by people of at least 18 years and that no data from minors is collected.
- One place for the version and effective date of the legal texts (`app/shared/legal.py`), rendered in the privacy policy, consent, terms and cookies texts.
- Configurable sender (`FROM_EMAIL`) and Nominatim contact (`NOMINATIM_CONTACT`); production refuses placeholder addresses.
- Rolling access log in the proxy (100 MiB, 30 files, 90 days).
- Production-like end-to-end suite (`make e2e-prodlike`): TLS in front of the real proxy, an S3 stand-in for R2, Mailpit and a Turnstile siteverify stub, covering visitors, organizations, admin, community limits, service outages and seed safety.
- Local Playwright suite covering every launch flow, the proxy, an invalid Turnstile token, a mail outage and a phone viewport.
- Read-only Playwright variant for a deployed server (`e2e/playwright.staging.config.ts`).
- Secrets can be read from files in `/run/secrets` (one per variable name) when that directory exists; environment variables and `.env` still take priority.


### Fixed
- A spent or expired panel login link no longer says "Ir al panel" to anyone: the same organization's session goes to the panel with a notice, another organization's session is offered a sign-out, and nobody else is offered a new link.
- Photo storage that does not answer gives a clear 503 message inside the form instead of a generic 500; `/robots.txt` and `/sitemap.xml` now exist, built from `BASE_URL` with public pages and active animals only.
- Behind a TLS terminator the proxy no longer overwrites `X-Forwarded-Proto`, so absolute URLs, static assets and the admin cookie use https.
- Forms refused by the server (Turnstile, rate limit, validation, mail failure) now show their message inside the form; HTMX does not swap 4xx responses by default.

### Changed
- A visitor comment is published, with its date, only after the administrator approves it; before that the page says "Comentario en revisión", after a rejection "Un comentario fue revisado y no se publicó." The review page for an organization follows the same rule. A discarded report never shows its comment.
- The privacy policy describes the 500-character limit and the review of comments.
- The panel pages (dashboard, animal, campaign, profile, access, renewal, notices) use the site design.
- 404, 500 and generic error pages use the site layout (header, footer, styles) instead of a bare page.
- Visitor comments on community reports are no longer shown on public pages, on the review page or in emails: the reason and the vote count show at once and a "Comentario en revisión" label stands in for the text. Comments are limited to 500 characters (form counter, schema and data layer) and stay stored.
- The thank-you after a report says what happens next: comment review, notice to the organization at the vote threshold and automatic application after 72 hours.
- Place names are written once the same way everywhere (`Bogotá, D.C.`, connectors in lowercase).
- Spanish texts of the 404 and 500 pages use neutral Spanish.
- The home page shows the next published campaign (or a neutral message when there is none) instead of a fixed date, and every public "publish a campaign" link leads to the organization panel, where campaigns are published; the admin form and its permissions are unchanged.
- Visible texts, emails and legal texts no longer use the first person plural (wording only: same promises, periods, data, rights and controller); the home page drops "national network" and "certified veterinarians", which the platform cannot back.
- Privacy policy: Unsplash removed, R2 noted as serving photos to the browser, the retention of server and proxy logs set to 90 days and the controller's phone number shown only on the controller line.
- Contact addresses (`security@`, `info@`, `miguel@`) are on `sosanimales.app`; a test keeps the previous mail and launch hosts out of the repository.
- The image version label now follows `pyproject.toml` (it still said 1.4.0), a test keeps them in step, and the reverse-proxy runbook describes the Cloudflare and `TRUSTED_PROXY_IPS` setup.
- Form controls use 16 px text and the media route answers 404 without a media directory and serves WebP as `image/webp`.

### Security
- Secret link tokens (`/panel/entrar`, `/panel/renovar`, `/sources/confirm`, `/reportes`) are replaced by `[redacted]` in every log line, including uvicorn's access log, which kept them in clear.
- The seed never deletes rows (the department reload path is gone, departments are upserted like municipalities), fails when the catalog files are missing, and `--demo` refuses to run with `APP_ENV=production`; a test checks that no migration inserts data.
- Production refuses weak, example or identical signing keys.
- Every `/admin` POST requires a same-site Origin.
- The proxy pins caddy-waf v3.10.0 (Coraza 3.9.0, CRS 4.32.0) by digest and keeps the application's `Referrer-Policy`.
- The hero banner is served from a local SVG, so the home page no longer loads images from Unsplash.
- The container verification step no longer streams the signed attestations into the CI log and has timeouts and retries.
- OpenVEX statements for the `libsqlite3-0` FTS5 findings and the glibc and krb5 findings of the base image.
- The pushed multi-architecture image is now scanned for each platform (`linux/amd64` and `linux/arm64`); the OpenVEX statements, which were tied to `arch=amd64`, apply to both because the packages and versions are the same (VEX v8, review before 2027-01-19).
- The proxy takes the visitor address from `CF-Connecting-IP` only when the connection comes from Cloudflare, and uses it (`{client_ip}`) for the rate limit and the forwarded headers.
- The proxy accepts bodies of up to 27 MiB on the photo routes, enough for a form with 5 photos (the previous 10 MB refused large photos), and 256 KiB elsewhere.
- The proxy answers 415 to bodies of an unexpected type and 413 to oversized ones before the WAF reads them; a single upload of a few MB could otherwise keep the WAF at full CPU.

### Dependencies
- Base images: PostgreSQL 17.4 → 17.12 and Valkey 8.0.2 → 8.0.14 (Alpine, pinned by digest). Trivy HIGH/CRITICAL findings drop from 113 to 33 (all in the upstream image's own busybox and `gosu`, which our `user: 70:70` never runs) and from 27 to 0; the remaining ones are documented in `docs/security/accepted-risks.md`, to be reviewed by 2027-01-19.
- bcrypt 5.1.0, httpx 0.29.0, python-multipart 0.0.34, ruff 0.17.7.

### Removed
- The "OFICIAL" badge next to the logo and the "Proyecto Soberano" line in the footer; "Oficial Verificada" labels now read "Verificada".

## [1.4.0] - 2026-12-18

### Upgrade notes
- **Breaking:** the management PIN is gone. The migrations drop the PIN columns and a downgrade restores them empty. Organizations now use the panel, so each needs a valid contact email, and only `verified` and active ones appear on public pages.
- **Breaking:** every animal expires 60 days after publication. Existing available or in-treatment animals older than that are hidden as soon as the migrations run, until their organization renews them.
- Required with `APP_ENV=production` (set it explicitly; the default is `development`): `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`, `R2_PUBLIC_URL`, `MEDIA_PUBLIC_ORIGIN`, `ADMIN_EMAIL`, an `https` `BASE_URL` (exactly the origin browsers use) and real `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY`.
- Schedule `python -m app.cli housekeeping` hourly and alert on a non-zero exit.
- Set `RUN_MIGRATIONS=false` and `RUN_SEED=false` in production and run `alembic upgrade head` and `python -m seed` as a one-off step before the new version.
- Scrape `METRICS_PORT` (9100) from the private network and never publish it.

### Added
- Organization panel entered through a single-use link sent by email (15 minutes), with a two-hour session, an audit trail and an admin button to send the link.
- Organizations publish and manage their animals (photos included) and campaigns from the panel; the administrator is told of new campaigns.
- Organizations can put back to available an in-treatment animal or one they retired themselves; adoptions and records retired by the admin are not undone.
- Organizations edit their description, logo and WhatsApp from the panel; the public profile shows them.
- Registration confirms the contact email before reaching the admin, who verifies or rejects with a reason; the organization is told by email.
- Animals expire after 60 days (`ANIMAL_TTL_DAYS`); organizations renew them from the panel or from an emailed link.
- `python -m app.cli housekeeping` for the private cron: expiry warnings, expired animals, finished campaigns, unanswered reports and purge.
- Community votes only flag a report; the organization confirms or rejects it through a single-use link valid for 72 hours.
- One community vote per network (IPv4 /24, IPv6 /64) and browser, stored as keyed digests.
- Cloudflare Turnstile on public forms.
- Photo pipeline: content validation, metadata and GPS removal, WebP resize and thumbnails.
- Link previews (Open Graph) on the home page, animals, campaigns and organizations.
- Open data page `/datos` with CSV files of public records, without contact data, under CC BY 4.0.
- Daily demand counters without personal data; contact buttons go through `/animals/{id}/contactar`.
- Prometheus metrics on a separate port (`METRICS_PORT`).
- `APP_ENV`: production refuses to start without object storage.
- `RUN_MIGRATIONS` and `RUN_SEED` switch off those start-up steps.
- `MEDIA_PUBLIC_ORIGIN` for the development proxy CSP `img-src`.

### Changed
- The privacy policy describes the data, cookies, processors, international transfer, retention and Ley 1581 rights as the code handles them.
- Editing a campaign from the panel renews its freshness date.

### Fixed
- Campaign dates are compared with the Colombian clock (`America/Bogota`) when creating, searching and finishing campaigns; stored values are unchanged.

### Removed
- The 4-digit management PIN: database columns (migration), adopt and retire routes, rate limits and emails.
- The anonymous animal publishing form and `PUBLIC_ANIMAL_FORM`; `/animals/new` redirects to the panel access page.
- The external placeholder image used when R2 was not configured.

### Security
- Signing out of the panel revokes the session, so a copied cookie stops working.
- Public pages show only verified and active organizations, including their animals, campaigns and municipalities.
- Retired and expired animals no longer appear on any public page.
- Organization registration requires a valid contact email; removed the placeholder recipient addresses. The admin organization editor also requires one and logs when it changes.
- Escaped user data in HTML responses and inline handlers; error pages no longer expose exception text.
- Booking and reference links must be http or https addresses.
- OpenVEX `not_affected` statement for `CVE-2026-137717` (krb5 KDC, not shipped in the image).

## [1.3.1] - 2026-12-15

### Security
- Scoped write permissions (`packages: write`, `id-token: write`, `attestations: write`) strictly to the push-only `publish` job in `.github/workflows/container.yml`, and enforced digest-only push → Trivy scan → Cosign sign/attest/verify → `docker buildx imagetools create` tagging with org-level GHCR rollback.
- Pinned PostgreSQL (`17.4-alpine`) and Valkey (`8.0.2-alpine`) CI service images by immutable `@sha256` digest in `.github/workflows/test.yml`.
- Upgraded `dnspython` (`2.9.0` → `2.9.2`, `CVE-2026-128089`) and `opentelemetry-api` (`1.45.1` → `1.46.1`, `CVE-2026-126360`) in `uv.lock`.
- Applied Debian security updates (`apt-get upgrade`) and refreshed `python:3.12-slim-bookworm` `@sha256` base digest in `Dockerfile`.
- Updated `vex/sos-animales-vex.json` with `not_affected` OpenVEX statements for unfixed base OS CVEs (`dpkg`, `krb5`, `zlib1g`).

### Changed
- Removed host-symlink fallback in `tools/install.sh` so `make tools` always installs the SHA256-verified pinned `trivy` binary (`0.76.0`).
- Added `commit-message.prefix: "chore(deps)"` to `.github/dependabot.yml`.
- Replaced `LICENSE` pointer with the full GNU AGPL-3.0 text and aligned `Dockerfile` OCI license label (`AGPL-3.0-only`).
- Synchronized `README.md`, `SECURITY.md`, `.env.example`, `docker-compose.yml`, `pyproject.toml`, and `app/main.py` to `v1.3.1`.

## [1.3.0] - 2026-11-06

### Added
- **Lightweight Case Governance via Email & PIN**:
  - Added `POST /animals/{id}/deactivate` endpoint allowing rescuers and shelters to immediately retire/deactivate publications using their 4-digit security PIN without user accounts or passwords.
  - Updated management notification email in `app/shared/email.py` with clear bilingual/Spanish instructions for both adopting and retiring listings.
  - Enhanced animal profile detail page (`profile_detail.html`) with dual-action PIN management (Adopt or Deactivate).
- **Admin Panel Soft-Delete Clarification & Filters**:
  - Added status filtering tabs (`Todas`, `Activas`, `Inactivas` / `Programadas`, `Canceladas` / `Disponibles`, `Adoptados`, `Inactivos`) in `/admin/sources`, `/admin/sterilizations`, and `/admin/animals`.
  - Added one-click reactivation endpoints (`POST /admin/sources/{id}/reactivate`, `POST /admin/sterilizations/campaigns/{id}/reactivate`) to quickly restore mistakenly deactivated records.
  - Added clean cascade deletion of related community reports when permanently purging animals in `/admin/animals/{id}/delete`.
- **Nationwide Default Loading on Sterilization Map**:
  - Updated `/sterilization/campaigns` route to accept optional `municipality` query parameter defaulting to `None`.
  - Updated `find_nearby_campaigns` tool to query scheduled campaigns nationwide when no municipality filter is provided, enabling Leaflet `map.fitBounds` to display all active surgical points across Colombia upon landing.

## [1.2.0] - 2026-11-03

### Added
- **Email Provider Adapter Architecture**:
  - Implemented modular `EmailProvider` protocol supporting dynamic provider dispatching via `.env` configuration.
  - Added modern `ResendEmailProvider` utilizing Resend REST API (`POST https://api.resend.com/emails`) over HTTPS (port 443) via `httpx`.
  - Added backward-compatible fallback to `SMTP_PASSWORD` when formatted with `re_` prefix for frictionless onboarding.
  - Added operational CLI diagnostics via `python -m app.cli test-email [--to email]` with provider awareness and credential testing (`GET /api-keys`).
  - Added default configuration values in `app/config.py` preventing startup errors when running without legacy SMTP environment variables.

### Changed
- Refactored traditional SMTP delivery into `SmtpEmailProvider` without modifying existing behavior or security semantics (CWE-532 log sanitization).
- Updated `.env.example` with detailed instructions for selecting between `EMAIL_PROVIDER=smtp` and `EMAIL_PROVIDER=resend`.
- Upgraded Python dependencies: `fastapi` (0.162.0), `alembic` (1.20.1), `boto3` (1.43.123).
- Upgraded developer tool dependencies: `ruff` (0.17.2), `pytest-asyncio` (1.4.1).
- Upgraded CI GitHub Actions: `astral-sh/setup-uv` (v10.3.2), `docker/login-action` (v4.7.0).

## [1.1.0] - 2026-11-02

### Added
- **Full Admin CRUD Management Suite**:
  - Implemented centralized administrative management interfaces for **Fundaciones & Refugios** (`/admin/sources`), **Jornadas de Esterilización** (`/admin/sterilizations`), and **Peluditos en Adopción** (`/admin/animals`).
  - Added full create, edit, deactivate/delete, and status update capabilities protected by `Role.ADMIN` session authentication.
  - Added responsive sub-navigation tabs across all admin sections with Warm Humanist styling and accessible SVG icons.
- **Accessible Lightbox Modal & Responsive Photo Gallery**:
  - Added click-to-zoom interactive modal lightbox for full-resolution pet photo viewing with accessible keyboard controls (Escape to close) and focus management.
  - Updated pet photo containers with adaptable aspect ratios and subtle backdrop to prevent clipping or cropping of vertical portrait photos.
  - Unified photo gallery in animal detail view to render all uploaded images (N=3+), fixing previous thumbnail hiding bug and allowing switching back to primary photo.
- **Resilient SMTP Transport & Live Diagnostics CLI**:
  - Added automatic detection for SSL direct connection (`smtplib.SMTP_SSL`) on port 465 alongside STARTTLS on port 587 with strict 10s socket timeout.
  - Added operational CLI diagnostic command `python -m app.cli test-smtp [--to email]` and Makefile target `make test-smtp` for live end-to-end verification.

### Fixed
- **Leaflet Marker Asset 404 Resolution**:
  - Resolved relative CSS marker image lookup (`marker-icon.png`, `marker-shadow.png`) by synchronizing assets to `app/static/css/vendor/images/` and configuring explicit `L.Icon.Default.imagePath`.
- **Adoption Policies Terms Acceptance Validation**:
  - Fixed client-side validation in `profile_form.html` to prevent bypassing adoption policies terms agreement on form submission.
  - Enforced strict `accept_terms: bool = Form(False)` default in FastAPI endpoint to require explicit affirmative consent under Ley 1581 de 2012.

## [1.0.3] - 2026-11-01

### Added
- **Zero-CDN Offline Vendor Assets**:
  - Downloaded, validated, and vendored official pinned distributions of HTMX (`v2.0.4`) and Leaflet (`v1.9.4`) into `app/static/js/vendor/` and `app/static/css/vendor/` with complete marker images in `app/static/images/vendor/leaflet/`.
  - Added deterministic automated tool `tools/vendor.sh` and `make vendor` target with pre-flight Gate 0 checks, linter sweeps, and Trivy filesystem vulnerability gates before downloading and unpacking.
- **Official Favicon Integration**:
  - Organized project favicon into `app/static/favicon.ico` with dedicated FastAPI endpoint (`GET /favicon.ico`) and layout head linkage across all HTML templates.

### Security
- **Perimeter CSP Zero-CDN Hardening**:
  - Stripped external CDNs (`unpkg.com`, `cdn.jsdelivr.net`) from Content Security Policy headers in `proxy/Caddyfile`, eliminating third-party supply-chain and tracking vectors while restricting tile and asset connections to self and OpenStreetMap.

## [1.0.2] - 2026-10-30

### Added
- **Multi-Arch OCI Container Build**:
  - Enabled multi-architecture OCI build and publish for `linux/amd64` and `linux/arm64` using `docker/setup-qemu-action` in `.github/workflows/container.yml` with Cosign keyless signing and SLSA build provenance attestations.
- **Perimeter Caddy WAF Reverse Proxy (`proxy/`)**:
  - Added hardened Caddy WAF distribution integration (`Dockerfile`, `Caddyfile`, `README.md`) based on `ghcr.io/developmi/caddy-waf:v3.6.2` featuring Coraza WAF in `DetectionOnly` mode, 10MB multipart photo upload body limits, perimetral rate limiting, and customized Content Security Policy supporting Leaflet OpenStreetMap tiles and HTMX.
- **Dual Emergency Maintenance Mode**:
  - Implemented full-stack maintenance mode (`app/shared/maintenance.py`, `app/cli.py`, `MaintenanceMiddleware`) with interactive HTMX toggle in Admin Panel (`/admin/`), operational CLI commands (`python -m app.cli maintenance on|off|status` / `make maintenance-on|off`), Valkey state persistence with local sentinel file fallback, and HTTP 503 Warm Humanist maintenance page (`app/shared/templates/maintenance.html`) while preserving `/health/*`, `/auth/*`, `/admin/*`, and `/static/*`.

### Changed
- **Automated Test Backing Services**:
  - Enhanced `Makefile` (`make test`, `make test-services`) to automatically initialize, migrate, and seed backing PostgreSQL and Valkey services before running integration tests.

## [1.0.1] - 2026-10-25

### Added
- **Statutory Data Governance & Privacy Compliance**:
  - Integrated strict compliance with Colombian Law 1581 of 2012 / SIC Concept 18-174082 requiring explicit statutory consent on `POST /sources/register` and `POST /community/update`.
- **NIST SP 800-63B Anti-Brute Force Protection**:
  - Added global per-entity 15-attempt circuit breaker on animal profile PIN validation (`POST /animals/{id}/adopt`).
- **Dual-Key Community Voting Anti-Rotation**:
  - Enforced anti-rotation voting rate limiting via subnet key combined with signed `sos_voter_token` HTTP cookie.

### Security
- **Anonymized IP Privacy Hashing**:
  - Implemented daily-salted `HMAC-SHA256(SECRET_KEY + YYYY-MM-DD, subnet)` with `/64` IPv6 normalization across all Valkey rate limit keys.
- **Production Baseline Sanitization**:
  - Segregated synthetic demo fixtures (`seed/demo.py`) from the production catalog, ensuring zero synthetic demo data on container startup.
- **Loopback Ingress Hardening**:
  - Restricted default Docker container port mapping to `127.0.0.1:${WEB_PORT:-8000}:8000` for Caddy and Tailscale VPS deployments.

## [1.0.0] - 2026-10-23

### Added
- **Comprehensive Contract & TDD Shield (92% Global Coverage)**:
  - 293 automated tests across `animals`, `sterilization`, `community`, `sources`, `verification`, `auth`, and `shared/security` with 100% router and security coverage.
- **Dynamic Foundation Selector on Animal Publishing (`GET /animals/new`)**:
  - Replaced hardcoded `source_id=1` with dynamic active foundation selector and `?source_id=` pre-selection from foundation profiles.
- **Supply Chain & CI/CD Governance**:
  - Added `.github/dependabot.yml` monitoring `uv`, `github-actions`, and `docker` ecosystems weekly.
- **Core Domain Modules**:
  - `sterilization`: Management and geo-search for sterilization campaigns and permanent fixed points.
  - `sources`: Shelter and foundation registry with structured two-tier validation.
  - `animals`: Pet adoption profiles with photo management via Cloudflare R2 (`boto3`).
  - `community`: Citizen status reporting with IP rate-limiting in Valkey and voting thresholds.
  - `verification`: Veterinarian checklist and on-site inspection workflows.
  - `auth`: Admin session governance with bcrypt, JWT (`PyJWT`), and secure httpOnly cookies.
- **SRE & Reliability**:
  - Decoupled health probes: `GET /health/live` and `GET /health/ready` verifying PostgreSQL and Valkey.
  - Resilient SQLAlchemy async engine with `pool_pre_ping=True`, timeouts, and pool limits.
  - Reverse proxy header forwarding (`ProxyHeadersMiddleware`) for accurate client IP rate limiting.
- **Security & Hardening**:
  - Multi-stage rootless `Dockerfile` running as unprivileged `appuser:10001` with `uv`.
  - Hardened `docker-compose.yml` with `cap_drop: [ALL]`, `no-new-privileges:true`, and loopback `127.0.0.1` port bindings.
  - Sanitized logging: zero plaintext PIN exposure in stdout and HTML responses.
  - OpenVEX governance template (`vex/sos-animales-vex.json`).
- **CI/CD Automation**:
  - Hardened GitHub Actions workflows (`lint.yml`, `test.yml`, `container.yml`) with immutable SHA-40 action pinning and least-privilege `permissions: {}`.
  - Automated OCI container building and Trivy vulnerability scanning (`container.yml`).
