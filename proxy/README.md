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
| `MEDIA_PUBLIC_ORIGIN` | empty | Public origin of the photo bucket (for example `https://media.example.org`), added to the CSP `img-src`. This file is for development; the production CSP is defined in the private infrastructure repository. |

---

## Tailscale & Private VPS Integration

When deploying behind Tailscale on a private VPS:
1. Ensure `ports: - "127.0.0.1:80:80"` (or your Tailscale interface IP) is bound to prevent unwanted public access.
2. Caddy automatically passes the client IP through `X-Forwarded-For`, which FastAPI uses for its daily-salted HMAC privacy hashing and voting rate limiting.

## Metrics

The application serves Prometheus metrics on `METRICS_PORT` (9100 by default), a separate port that this proxy does not publish. Keep it that way: scraping over the private network is configured in the private infrastructure repository.
