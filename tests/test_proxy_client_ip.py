"""Guards for the proxy configuration that resolves the real visitor address behind Cloudflare."""

import re
from pathlib import Path

PROXY = Path(__file__).resolve().parent.parent / "proxy"
RANGES = PROXY / "cloudflare-ips.caddy"
CADDYFILE = PROXY / "Caddyfile"


def _ranges() -> list[str]:
    text = RANGES.read_text()
    line = next(
        entry
        for entry in text.splitlines()
        if entry.startswith("trusted_proxies static")
    )
    return line.split()[2:]


def test_cloudflare_ranges_are_pinned_with_their_date() -> None:
    text = RANGES.read_text()
    assert re.search(r"^# .*fetched on 20\d\d-\d\d-\d\d", text, re.M)
    assert "cloudflare.com/ips-v4" in text and "cloudflare.com/ips-v6" in text


def test_cloudflare_ranges_include_v4_and_v6_networks() -> None:
    ranges = _ranges()
    assert "173.245.48.0/20" in ranges and "104.16.0.0/13" in ranges
    assert "2400:cb00::/32" in ranges and "2606:4700::/32" in ranges
    assert len(ranges) >= 20
    assert all(re.fullmatch(r"[0-9a-f:.]+/\d+", item) for item in ranges)
    assert "0.0.0.0/0" not in ranges and "::/0" not in ranges


def test_caddyfile_trusts_only_the_listed_ranges_and_reads_cf_connecting_ip() -> None:
    text = CADDYFILE.read_text()
    assert "cloudflare-ips.caddy" in text
    assert "client_ip_headers CF-Connecting-IP" in text
    assert "trusted_proxies_strict" not in text


def test_rate_limit_and_forwarded_headers_use_the_resolved_client_ip() -> None:
    text = CADDYFILE.read_text()
    assert "key {client_ip}" in text
    assert "header_up X-Forwarded-For {client_ip}" in text
    assert "header_up X-Real-IP {client_ip}" in text
    assert "{remote_host}" not in text
