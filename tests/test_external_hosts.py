"""Public pages load nothing from outside, except the hosts the CSP allows on purpose."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "app"

# Hosts that may serve scripts, frames, images, styles or fonts to a visitor
ALLOWED = {"challenges.cloudflare.com"}

# Tags that make the browser fetch the URL by itself (links the visitor clicks are not loads)
LOADS = re.compile(
    r"<(?:script|img|iframe|source|video|audio|embed)\b[^>]*?\bsrc=[\"']?(https?://[^/\"'\s>]+)"
    r"|<link\b[^>]*?\bhref=[\"']?(https?://[^/\"'\s>]+)"
    r"|url\(\s*[\"']?(https?://[^/\"')\s]+)",
    re.IGNORECASE,
)

FILES = sorted(
    p
    for pattern in ("**/*.html", "static/css/*.css")
    for p in ROOT.glob(pattern)
    if "vendor" not in p.parts
)


def test_the_scan_sees_the_templates() -> None:
    assert len(FILES) > 20


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_template_loads_from_an_outside_host(path: Path) -> None:
    hosts = {
        next(group for group in match.groups() if group).split("//", 1)[1]
        for match in LOADS.finditer(path.read_text(encoding="utf-8"))
    }
    assert hosts - ALLOWED == set()


def test_the_scan_would_catch_the_old_hero() -> None:
    html = '<img class="x" src="https://images.unsplash.com/photo-1?w=1" />'
    assert LOADS.search(html) is not None


def test_the_home_hero_is_a_local_file() -> None:
    home = (ROOT / "shared" / "templates" / "home.html").read_text(encoding="utf-8")
    assert "images/hero.svg" in home
    assert (ROOT / "static" / "images" / "hero.svg").is_file()
