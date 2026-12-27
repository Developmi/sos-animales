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


def _bytes(value: str) -> int:
    number, unit = re.fullmatch(r"(\d+)(MiB|MB|KiB|KB)?", value).groups()  # type: ignore[union-attr]
    factor = {None: 1, "KB": 1000, "KiB": 1024, "MB": 1000**2, "MiB": 1024**2}[unit]
    return int(number) * factor


def test_upload_limits_fit_a_form_with_all_its_photos() -> None:
    from app.domains.panel.animals import MAX_PHOTOS
    from app.shared.media import MAX_INPUT_BYTES

    text = CADDYFILE.read_text()
    caddy = max(_bytes(value) for value in re.findall(r"max_size\s+(\S+)", text))
    coraza = int(re.search(r"SecRequestBodyLimit\s+(\d+)", text).group(1))  # type: ignore[union-attr]
    assert caddy > MAX_PHOTOS * MAX_INPUT_BYTES
    # Caddy must cut first, so the oversized request gets a quick 413
    assert coraza > caddy


def test_checks_that_must_precede_the_waf_sit_in_a_route_before_it() -> None:
    """`order coraza_waf first` runs the WAF ahead of loose directives; only a route keeps the written order."""
    text = CADDYFILE.read_text()
    site = text[text.index(":80 {") :]
    route = site[site.index("route {") :]
    waf = route.index("import waf")
    for before in (
        "respond @sensitive_paths",
        "respond @unexpected_body",
        "request_body",
    ):
        assert 0 <= route.index(before) < waf, before
    assert "import waf" not in site[: site.index("route {")]


def test_proxy_does_not_overwrite_the_forwarded_scheme_with_its_own() -> None:
    """The proxy listens on plain HTTP behind TLS: `{scheme}` would always say http and the app would
    build http:// links (blocked as mixed content). Caddy's default keeps X-Forwarded-Proto from
    trusted proxies and sets its own for anyone else."""
    text = CADDYFILE.read_text()
    assert not re.search(r"header_up\s+X-Forwarded-Proto", text)
