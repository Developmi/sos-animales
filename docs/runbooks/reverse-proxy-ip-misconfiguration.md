# Runbook: Reverse Proxy IP Misconfiguration & Rate Limit Lockout

**Alert ID:** `AUTH_RATELIMIT_SPIKE`  
**Severity:** HIGH  
**Domain:** AppSec / Networking  

---

## 1. Description & Symptoms
Legitimate admin logins or multiple users are getting blocked with HTTP 429 (`Too Many Requests`) simultaneously across distinct client sessions.

## 2. Root Cause
The application does not see the visitor's address, so every request counts against the address of the proxy (or of Cloudflare). This happens when one link of the chain is wrong:

- **Cloudflare to proxy:** the proxy (`proxy/Caddyfile`) trusts only the Cloudflare ranges in `proxy/cloudflare-ips.caddy` and reads `CF-Connecting-IP` (`client_ip_headers`) only when the connection comes from one of them. If Cloudflare changed its ranges, or the traffic reaches the proxy through another path (a tunnel, a load balancer), `{client_ip}` falls back to the address of the connection.
- **Proxy to app:** the proxy sends the address in `X-Forwarded-For` and `X-Real-IP` (`{client_ip}`). The app accepts `X-Forwarded-For` only from the networks listed in the `TRUSTED_PROXY_IPS` environment variable, which must include the network of the proxy. It is a comma-separated list of IPs or CIDR ranges; do not use wildcards.

## 3. Diagnostic Steps
1. Inspect the client address logged by the proxy (JSON access log, field `request.client_ip`, in `/data/logs/access.log`) and by the app:
   ```bash
   docker compose logs web --tail 50 | grep "check_login_rate_limit"
   ```
2. If the address is the same for every external user, find out whose it is:
   - A Cloudflare address (check it against `proxy/cloudflare-ips.caddy` or https://www.cloudflare.com/ips-v4 and https://www.cloudflare.com/ips-v6): the proxy is not reading `CF-Connecting-IP`. Check that the request really goes through Cloudflare and that the ranges file is current; refresh it and rebuild the proxy image if Cloudflare changed its list.
   - The address of the proxy container (for example in `172.16.0.0/12`): the app is not accepting `X-Forwarded-For`. Check that `TRUSTED_PROXY_IPS` includes the network of the proxy (`docker network inspect <network>`).
   - `127.0.0.1`: the app is being reached directly or from a sidecar that is not trusted.
3. `CF-Connecting-IP` is honoured only when the connection itself comes from a trusted Cloudflare range, so a request sent by hand from inside the network cannot spoof it; read the resolved address in the proxy access log instead.

## 4. Remediation Actions
1. Fix the link that failed: refresh `proxy/cloudflare-ips.caddy`, or set `TRUSTED_PROXY_IPS` to include the network of the proxy, and restart the affected container. The origin must stay reachable only through Cloudflare or the tunnel; otherwise anyone can reach it directly.
2. Flush the temporary lockout key in Valkey if admin is locked out:
   ```bash
   docker exec -it sos_animales_valkey valkey-cli KEYS "ratelimit:login:*" | xargs -r docker exec -i sos_animales_valkey valkey-cli DEL
   ```
