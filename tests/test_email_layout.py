"""Every transactional email shares one layout and keeps its link intact."""

import html
import re
from pathlib import Path

import pytest

from app.shared.email import _templates

DIRECTORY = Path("app/shared/templates/email")
TOKEN_LINK = "https://sosanimales.app/panel/entrar/Tok_en-1.2~x?a=1&b=2"
CONTEXT = {
    "name": "Fundación <Huellas>",
    "type": "Refugio o albergue",
    "municipality": "bogotá d.c.",
    "department": "cundinamarca",
    "contact_email": "contacto@sos-e2e.com",
    "registered": "27/12/2026",
    "animal": "Canelo",
    "expires": "31/12/2026",
    "source": "Fundación Huellas",
    "title": "Jornada de abril",
    "label": "ya fue adoptado",
    "reason": "Faltan datos de contacto.",
    "link": TOKEN_LINK,
}
NAMES = sorted(p.stem for p in DIRECTORY.glob("*.html") if not p.name.startswith("_"))
WITH_BUTTON = [n for n in NAMES if n not in ("report_applied", "source_rejected")]


def render(name: str, kind: str) -> str:
    return _templates.get_template(f"{name}.{kind}").render(CONTEXT)


def test_every_email_has_a_text_and_an_html_part() -> None:
    assert len(NAMES) >= 9
    for name in NAMES:
        assert (DIRECTORY / f"{name}.txt").exists(), name


@pytest.mark.parametrize("name", NAMES)
def test_the_html_is_a_responsive_table_layout_with_dark_mode(name: str) -> None:
    page = render(name, "html")
    assert '<html lang="es"' in page
    assert '<meta name="color-scheme" content="light dark">' in page
    assert "prefers-color-scheme: dark" in page
    assert "max-width:600px" in page.replace(" ", "")
    assert "<table" in page and 'role="presentation"' in page
    assert re.search(r"font-size:\s*16px", page)
    assert "SOS Animales" in page
    assert 'class="preheader"' in page


@pytest.mark.parametrize("name", NAMES)
def test_the_html_loads_nothing_from_outside(name: str) -> None:
    page = render(name, "html")
    assert not re.search(r"<(img|link|script|iframe)\b", page, re.I)
    assert "@import" not in page and not re.search(r"url\(", page, re.I)


@pytest.mark.parametrize("name", NAMES)
def test_the_footer_explains_the_reason_and_gives_the_contact(name: str) -> None:
    for kind in ("html", "txt"):
        body = render(name, kind)
        assert "info@sosanimales.app" in body, (name, kind)
        assert "Recibes este mensaje" in body, (name, kind)


@pytest.mark.parametrize("name", WITH_BUTTON)
def test_the_button_and_the_text_part_carry_the_same_untouched_link(name: str) -> None:
    page = render(name, "html")
    hrefs = [html.unescape(h) for h in re.findall(r'<a [^>]*href="([^"]+)"', page)]
    buttons = re.findall(r'<a [^>]*class="button[^"]*"[^>]*href="([^"]+)"', page)
    assert buttons, name
    assert html.unescape(buttons[0]) == TOKEN_LINK
    assert TOKEN_LINK in hrefs
    assert TOKEN_LINK in render(name, "txt")


@pytest.mark.parametrize("name", NAMES)
def test_the_wording_never_speaks_as_a_group(name: str) -> None:
    for kind in ("html", "txt"):
        body = render(name, kind).lower()
        assert not re.search(
            r"\b(nosotros|nuestr[oa]s?|podemos|tenemos|estamos)\b", body
        )


def test_user_supplied_names_are_escaped_in_the_html() -> None:
    page = render("source_verified", "html")
    assert "<Huellas>" not in page and "&lt;Huellas&gt;" in page
