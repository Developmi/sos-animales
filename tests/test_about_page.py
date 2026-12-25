"""The page that explains what SOS Animales is, and the wording rules around it."""

import ast
import re
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient

APP_DIR = Path(__file__).resolve().parent.parent / "app"

# First person plural: the project has one maintainer, so user-visible text
# uses "SOS Animales" as the subject or impersonal forms instead.
FIRST_PERSON_PLURAL = re.compile(
    r"\b(nosotros|nos|nuestr[oa]s?|escríbenos|contáctanos|avísanos|ayúdanos|"
    r"[a-záéíóúñ]{2,}(?:amos|emos|aremos|eremos|iremos)|hemos|pudimos|"
    r"recibimos|pedimos|medimos)\b",
    re.IGNORECASE,
)
# Forms that match the pattern but are not first person plural verbs.
NOT_A_VERB = {"ramos", "gramos", "ejemplos", "vamos", "reclamos"}


@pytest_asyncio.fixture
async def client(panel_client: AsyncClient) -> AsyncGenerator[AsyncClient, None]:
    """The app over the test transaction, since pages read the database."""
    yield panel_client


async def about(client: AsyncClient) -> str:
    response = await client.get("/acerca")
    assert response.status_code == 200
    return response.text


def plural_forms(text: str) -> set[str]:
    found = {m.group(0).lower() for m in FIRST_PERSON_PLURAL.finditer(text)}
    return found - NOT_A_VERB


def visible_template_text() -> dict[str, str]:
    """Template sources that people read, legal texts included."""
    files: dict[str, str] = {}
    for path in APP_DIR.rglob("templates/**/*"):
        if path.suffix not in {".html", ".txt"}:
            continue
        files[str(path.relative_to(APP_DIR))] = path.read_text(encoding="utf-8")
    return files


def visible_python_strings() -> dict[str, list[str]]:
    """String values in Python code that are not docstrings."""
    found: dict[str, list[str]] = {}
    for path in APP_DIR.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(
                node,
                ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
            )
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        }
        strings = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ]
        if strings:
            found[str(path.relative_to(APP_DIR))] = strings
    return found


@pytest.mark.asyncio
async def test_about_page_says_what_the_project_is(client: AsyncClient) -> None:
    text = await about(client)
    assert "<title>Qué es SOS Animales" in text
    assert text.count("<h1") == 1
    assert "iniciativa ciudadana" in text.lower()
    assert "Si quieres adoptar o esterilizar" in text
    assert "Si eres fundación o rescatista" in text


@pytest.mark.asyncio
async def test_about_page_states_what_it_is_not(client: AsyncClient) -> None:
    text = await about(client)
    assert "No es una fundación ni un refugio, y no recibe animales" in text
    assert "No atiende emergencias" in text
    assert "Línea 123" in text
    assert "No recibe pagos ni donaciones, y no permite vender animales" in text
    assert "Cada organización responde por lo que publica" in text


@pytest.mark.asyncio
async def test_about_page_names_the_person_and_one_contact(
    client: AsyncClient,
) -> None:
    text = await about(client)
    assert "Miguel Ángel Lozano Aguilar" in text
    assert "info@sosanimales.app" in text
    assert "/legal/privacy" in text
    assert not re.search(r"\b3\d{9}\b", text)


@pytest.mark.asyncio
async def test_about_page_makes_no_invented_claims(client: AsyncClient) -> None:
    lowered = (await about(client)).lower()
    for claim in ("testimon", "aliad", "millones", "red nacional", "certificad"):
        assert claim not in lowered


@pytest.mark.asyncio
async def test_about_page_has_share_metadata_and_description(
    client: AsyncClient,
) -> None:
    text = await about(client)
    assert 'property="og:title" content="Qué es SOS Animales' in text
    assert 'property="og:url" content="' in text
    assert text.count('property="og:url"') == 1
    assert re.search(r'og:url" content="[^"]+/acerca"', text)
    assert re.search(r'<meta name="description" content="[^"]{40,}"', text)


@pytest.mark.asyncio
async def test_about_page_is_accessible_and_mobile_ready(client: AsyncClient) -> None:
    text = await about(client)
    assert '<html lang="es">' in text
    assert 'name="viewport"' in text
    assert 'id="main-content"' in text
    assert "<h2" in text
    # Every list of "what it is not" is a real list, not line breaks.
    assert "<ul" in text and "<li" in text
    # No heading level is skipped: h1 then h2, never h3 without an h2.
    main = text.split('<main id="main-content">')[1].split("</main>")[0]
    assert "<h3" not in main


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/", "/animals/", "/sources/", "/legal/terms"])
async def test_about_page_is_linked_from_menu_and_footer(
    client: AsyncClient, path: str
) -> None:
    response = await client.get(path)
    assert response.status_code == 200
    assert response.text.count('href="/acerca"') >= 2


@pytest.mark.asyncio
async def test_home_links_to_the_about_page_and_drops_unfounded_claims(
    client: AsyncClient,
) -> None:
    text = (await client.get("/")).text
    assert "Red Nacional de Bienestar Animal" not in text
    assert "Red nacional" not in text
    assert "veterinarios certificados" not in text
    assert "Red ciudadana" in text
    assert "con fecha, lugar y requisitos" in text


def test_visible_templates_do_not_speak_in_first_person_plural() -> None:
    offenders = {
        name: sorted(plural_forms(text))
        for name, text in visible_template_text().items()
        if plural_forms(text)
    }
    assert offenders == {}


def test_visible_python_strings_do_not_speak_in_first_person_plural() -> None:
    offenders = {
        name: sorted({form for s in strings for form in plural_forms(s)})
        for name, strings in visible_python_strings().items()
        if any(plural_forms(s) for s in strings)
    }
    assert offenders == {}
