# SOS Animales — Perimeter Caddy WAF Proxy

Hardened perimeter reverse proxy for SOS Animales based on the official [Developmi Caddy WAF distribution (`ghcr.io/developmi/caddy-waf`)](https://github.com/Developmi/caddy-waf).

## Features

- **OWASP Coraza WAF & CRS v4:** Pre-configured in `DetectionOnly` mode for zero-impact deployment and threat profiling.
- **Multipart Photo Uploads:** Supports animal rescue and profile photo uploads up to 27 MiB per request (5 photos of 5 MiB per form) without body truncation or false positives. Caddy cuts first with a quick 413 (`request_body max_size 27MiB`); the Coraza `SecRequestBodyLimit` (29360128 bytes) sits just above it.
- **Body type and size checks before the WAF:** a `route` in the site block runs, in this order, the rate limit, the 403 for sensitive paths, a 415 for POST/PUT/PATCH bodies that are not `multipart/form-data` or `application/x-www-form-urlencoded` (octet-stream, text, JSON, no Content-Type), and the body limits (256 KiB, 27 MiB on `/panel/animales*` and `/panel/perfil` multipart), and only then the WAF. It must be a `route`: the global `order coraza_waf first` would otherwise make Coraza buffer and inspect the whole body first, and a 3 MB octet-stream body cost 47 s of CPU and a 26 MiB one exhausted 1 GiB of memory. Run the proxy container with a memory and CPU limit as well.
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
| `MEDIA_PUBLIC_ORIGIN` | empty | Public origin of the photo bucket (for example `https://media.sosanimales.app`), added to the CSP `img-src`. This file is for development; the production CSP is defined in the private infrastructure repository. |

---

## Tailscale & Private VPS Integration

When deploying behind Tailscale on a private VPS:
1. Ensure `ports: - "127.0.0.1:80:80"` (or your Tailscale interface IP) is bound to prevent unwanted public access.
2. Caddy automatically passes the client IP through `X-Forwarded-For`, which FastAPI uses for its daily-salted HMAC privacy hashing and voting rate limiting.

## Visitor address behind Cloudflare

Cloudflare terminates TLS and forwards each request from one of its edge addresses, shared by many visitors. Caddy trusts `CF-Connecting-IP` only when the connection comes from one of the networks in `cloudflare-ips.caddy` (fetched from https://www.cloudflare.com/ips-v4 and https://www.cloudflare.com/ips-v6; refresh the file and its date comment when Cloudflare changes the list). From any other source the header is ignored and the socket address is used.

The resolved `{client_ip}` is the key of the rate limit and the value sent to the app in `X-Forwarded-For` and `X-Real-IP`. The app takes it from `X-Forwarded-For` only when the proxy's own address is inside `TRUSTED_PROXY_IPS`: the default (`127.0.0.1,::1,100.64.0.0/10,172.16.0.0/12`) covers the Docker bridge networks used by `docker-compose.yml`; if the proxy runs somewhere else, add its network there.

This only holds if the origin accepts connections from Cloudflare (or a tunnel) and from nobody else. Closing the origin to Cloudflare is part of the deployment and the infrastructure code, not of this repository: without it anyone can reach the proxy directly and the rate limit falls back to the socket address, which is safe but coarse.

## Metrics

The application serves Prometheus metrics on `METRICS_PORT` (9100 by default), a separate port that this proxy does not publish. Keep it that way: scraping over the private network is configured in the private infrastructure repository.

## Logs and retention

| Log | Where it goes | Retention |
| :--- | :--- | :--- |
| Access log (JSON) | `/data/logs/access.log` | Rolled by Caddy at 100 MiB, at most 30 files, and every file older than 90 days (`roll_keep_for 2160h`) is deleted. Mount `/data/logs` as a writable volume; the proxy does not start without it. |
| Coraza audit log (matched or relevant transactions) | `/data/logs/coraza-audit.log` | Written by Coraza, not by Caddy, so Caddy cannot rotate it. The operator must expire it, for example with a daily `find /data/logs -name 'coraza-audit.log*' -mtime +90 -delete` job. |
| Caddy runtime log and the application log | Standard output of each container | Owned by the container runtime. Set a size and file limit on the logging driver (for example Docker `json-file` with `max-size` and `max-file`) or the agent that collects them, so nothing is kept longer than 90 days. |

The access log contains the client address and the requested path, which is the 90-day retention the privacy policy states for server logs.
