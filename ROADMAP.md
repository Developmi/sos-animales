# Roadmap — SOS Animales

Last reviewed at release **v1.4.1** (2026-12-27). The live site is <https://sosanimales.app>. This file says what is shipped and what comes next. Release details live in [`CHANGELOG.md`](./CHANGELOG.md); nothing here carries a date, an item is done when its "Done when" line holds.

## What SOS Animales is

An open data platform that puts three services on one map of Colombia:

1. Sterilization campaigns (free or low-cost, mobile and fixed points).
2. Animals available for adoption, with photos and status.
3. Verified foundations and shelters.

It does not handle money, has no public user accounts, no chat and no WhatsApp API. Organizations act through a single-use email link and a short panel session; the administrator moderates.

## Shipped and live (v1.4.1)

- **Public site:** home, search with map, campaign and animal pages, organization profiles with logo and description, "Acerca", open data, legal texts with one version and effective date (2026-12-27), `robots.txt` and `sitemap.xml`.
- **Organizations:** registration (18+ declaration), admin approval, panel entered with a single-use link (15 minutes, 2-hour session), publish and edit animals and campaigns, guided photo uploads with previews, weight and size hints, real field limits as hints, a list of community reports about their own records.
- **Community:** reports with per-network votes, flagging at the threshold, email to the organization and administrator, automatic application after 72 hours through housekeeping.
- **Manual moderation of comments:** a visitor comment stays hidden ("Comentario en revisión") until the administrator approves it in `/admin/comentarios`; reject and discard-report are available; personal data is highlighted for the reviewer; one grouped notice email, never carrying the text.
- **Admin:** CRUD, verification checklists, preview of any organization at `/admin/sources/{id}/preview`.
- **Email:** one styled, dark-mode-aware template for every transactional message, named sender and `Reply-To`.
- **Platform:** Postgres 17, Valkey, Cloudflare R2 for media, hourly housekeeping (`python -m app.cli housekeeping`), Prometheus metrics on a private port, secrets from `/run/secrets`.
- **Edge and supply chain:** pinned caddy-waf proxy behind Cloudflare (trusted ranges only), CSP, rate limits, signed and attested OCI images (SBOM, VEX, provenance) with Trivy gates on amd64 and arm64.
- **Tests:** pytest suite with an 80% coverage gate in CI, a local Playwright suite, and a production-like suite behind TLS and the real proxy (`make e2e-prodlike`).

## Next, in priority order

### 1. Review the WAF with real traffic, then switch to blocking
- **Why:** the rules run in `DetectionOnly`; blocking without data risks refusing real visitors.
- **Done when:** the audit log of a representative period has been read, false positives are covered by documented exclusions, and the mode is changed with the prodlike suite still green.

### 2. Harden the Content Security Policy
- **Why:** the policy still allows `unsafe-inline` (and `unsafe-eval` where a dependency needs it).
- **Done when:** inline scripts and styles are moved to files or covered by nonces/hashes, the edge (Cloudflare) is reviewed for headers it adds, and `01-visitor` of the prodlike suite asserts the stricter policy.

### 3. "Cómo publicar" page for organizations
- **Why:** foundations need one place that explains registration, the email link, photo guidance and moderation.
- **Done when:** the page is linked from the menu, the registration form and the welcome email, uses the upload guide values from `app/shared/uploads.py`, and has a page-layout test.

### 4. Operational follow-ups
- **Redact tokens in edge logs:** the Caddy access log and the Coraza audit log still hold link tokens in URLs. Done when they are masked at the source or the retention is shortened and documented.
- **VEX and Trivy review (2027-01-19):** revisit `vex/sos-animales-vex.json` (version 7) and the accepted Postgres image risk in `docs/security/accepted-risks.md`; move the digest if the official image was rebuilt.
- **Housekeeping cadence:** the comment notice and the 72-hour auto-apply depend on the hourly schedule in `compose.muscle1.yml`; add an alert when a run is missed.
- **caddy-waf version at the edge:** keep the deployed proxy on the version the prodlike suite pins; update both together.
- **Plausible analytics:** decide, and if adopted, add it to the CSP and the cookie/privacy texts first.

### 5. Low-severity items found during launch
- Photos of rejected duplicates are left in storage; delete them with the record.
- The public organization page lists retired animals; list only visible ones.
- A 16-bit grey PNG is rejected by the upload pipeline; accept it or explain it in the guide.
- Test-suite noise: Starlette `TestClient` deprecation, a SQLAlchemy teardown warning, an unawaited asyncpg cancel on exit.

## Out of scope

Donations or payments, chat, WhatsApp Cloud API, public user accounts, a public REST API for third parties, and an impact dashboard. Revisit only after the data volume justifies them.

## Definition of done for any item

Tests first (pytest or Playwright as it applies), `make check` green, CHANGELOG entry, docs and Spanish texts updated, migrations reversible, and no new secret or personal data in the diff.
