# SOS Animales — Perimeter Caddy WAF Proxy

Hardened perimeter reverse proxy for SOS Animales based on the official [Developmi Caddy WAF distribution (`ghcr.io/developmi/caddy-waf`)](https://github.com/Developmi/caddy-waf).

## Features

- **OWASP Coraza WAF & CRS v4:** Pre-configured in `DetectionOnly` mode for zero-impact deployment and threat profiling.
- **Multipart Photo Uploads:** Supports animal rescue and profile photo uploads up to 10 MB without body truncation or false positives.
- **Content Security Policy (CSP):** Zero-CDN hardened perimeter for SOS Animales frontend:
  - HTMX (Self-hosted `/static/js/vendor/htmx.min.js`)
  - Leaflet maps (Self-hosted `/static/js/vendor/leaflet.js` & `/static/css/vendor/leaflet.css`)
  - OpenStreetMap tiles (`*.tile.openstreetmap.org`)
  - Google Fonts / Self-hosted assets
- **Defensive Perimeter:** Automatically drops attempts to read `.env`, `.git`, `.aws`, database dumps, and configuration files.
- **Adaptive Rate Limiting:** Enforces perimeter burst control per IP (120 req/min).

---

## Quick Start with Docker Compose

Add the proxy service to your `docker-compose.yml` or run alongside:

```yaml
services:
  proxy:
    build:
      context: ./proxy
    image: sos-animales-proxy:local
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
    environment:
      - UPSTREAM_HOST=web:8000
    depends_on:
      web:
        condition: service_healthy
    networks:
      - sos_internal

networks:
  sos_internal:
    driver: bridge
```

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `UPSTREAM_HOST` | `web:8000` | Target FastAPI application host and port within the internal network. |
| `MEDIA_PUBLIC_ORIGIN` | empty | Public origin of the photo bucket (for example `https://media.sosanimales.developmi.com`), added to the CSP `img-src`. This file is for development; the production CSP is defined in the private infrastructure repository. |

---

## Tailscale & Private VPS Integration

When deploying behind Tailscale on a private VPS:
1. Ensure `ports: - "127.0.0.1:80:80"` (or your Tailscale interface IP) is bound to prevent unwanted public access.
2. Caddy automatically passes the client IP through `X-Forwarded-For`, which FastAPI uses for its daily-salted HMAC privacy hashing and voting rate limiting.

## Metrics

The application serves Prometheus metrics on `METRICS_PORT` (9100 by default), a separate port that this proxy does not publish. Keep it that way: scraping over the private network is configured in the private infrastructure repository.

## Logs and retention

| Log | Where it goes | Retention |
| :--- | :--- | :--- |
| Access log (JSON) | `/data/logs/access.log` | Rolled by Caddy at 100 MiB, at most 30 files, and every file older than 90 days (`roll_keep_for 2160h`) is deleted. Mount `/data/logs` as a writable volume; the proxy does not start without it. |
| Coraza audit log (matched or relevant transactions) | `/data/logs/coraza-audit.log` | Written by Coraza, not by Caddy, so Caddy cannot rotate it. The operator must expire it, for example with a daily `find /data/logs -name 'coraza-audit.log*' -mtime +90 -delete` job. |
| Caddy runtime log and the application log | Standard output of each container | Owned by the container runtime. Set a size and file limit on the logging driver (for example Docker `json-file` with `max-size` and `max-file`) or the agent that collects them, so nothing is kept longer than 90 days. |

The access log contains the client address and the requested path, which is the 90-day retention the privacy policy states for server logs.
