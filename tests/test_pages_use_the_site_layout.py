"""Every full page extends the site layout (stylesheet, header, footer); the rest are named fragments."""

import re
from pathlib import Path

import pytest
from httpx import AsyncClient

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = [
    p
    for p in (ROOT / "app").rglob("*.html")
    if "/macros/" not in str(p) and "/email/" not in str(p)
]
# Not pages: pieces swapped into a page, includes, or the maintenance screen that links the site stylesheet itself
NOT_FULL_PAGES = {
    "freshness_badge.html",
    "municipality_options.html",
    "nav.html",
    "footer.html",
    "cookie_consent_banner.html",
    "privacy_notice.html",
    "data_origin_badge.html",
    "error_not_found.html",
    "update_confirmation.html",
    "updates_list.html",
    "vote_status.html",
    "update_form.html",
    "visit_status.html",
    "verification_request_success.html",
    "register_success.html",
    "profile_list.html",
    "map_results.html",
    "admin_nav.html",
    "maintenance_card.html",
    "admin_campaign_edit.html",
    "admin_source_edit.html",
    "admin_animal_edit.html",
    "_fields.html",
    "base.html",
    "maintenance.html",
}


def test_every_page_template_extends_the_site_layout() -> None:
    offenders = [
        str(p.relative_to(ROOT))
        for p in TEMPLATES
        if p.name not in NOT_FULL_PAGES
        and not re.search(r"{%\s*extends\s", p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_the_standalone_maintenance_screen_links_the_site_stylesheet() -> None:
    html = (ROOT / "app/shared/templates/maintenance.html").read_text()
    assert "/static/css/sos-animales.css" in html


def test_no_template_loads_the_old_unrelated_stylesheet() -> None:
    offenders = [
        str(p.relative_to(ROOT))
        for p in TEMPLATES
        if "pico.min.css" in p.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/", "/nada-que-ver", "/panel/acceso", "/sources/"])
async def test_rendered_pages_carry_the_stylesheet_header_and_footer(
    panel_client: AsyncClient, path: str
) -> None:
    html = (await panel_client.get(path, follow_redirects=True)).text
    assert "sos-animales.css" in html
    assert "<nav" in html or 'class="nav' in html or "site-header" in html
    assert "<footer" in html
