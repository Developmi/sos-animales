"""Contract, integration, and edge-case tests for the Animals domain router.

Target module: app/domains/animals/router.py
Coverage target: >90%

Covers:
- GET /animals/ (Search landing page) with and without query params (species, department, municipality, page).
- GET /animals/list (HTMX fragment) with filters, status, and empty results.
- GET /animals/{animal_id} (Detail page) success (200) and not found (404).
- POST /animals/{animal_id}/edit (Contract test for missing edit route -> 404).
"""

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.database import get_db
from app.domains.animals.router import (
    animal_detail_page,
    get_animals_list_htmx,
    search_animals_page,
)
from app.domains.animals.tools import create_animal_profile
from app.domains.sources.models import Source
from app.main import app
from tests.conftest import jpeg_bytes

# ─────────────────────────────────────────────────────────────────────────────
# FIXTURES & HELPERS
# ─────────────────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def app_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """AsyncClient bound to app with get_db dependency overridden to isolated test db_session."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def active_source(db_session: AsyncSession) -> Source:
    """Creates and persists an active verified shelter source."""
    source = Source(
        name="Fundación Esperanza Animal",
        type="verified_shelter",
        municipality="Bogotá",
        department="Cundinamarca",
        contact_email="esperanza@animales.org",
        contact_whatsapp="+573001234567",
        is_active=True,
        status="verified",
    )
    db_session.add(source)
    await db_session.commit()
    await db_session.refresh(source)
    return source


@pytest_asyncio.fixture
async def inactive_source(db_session: AsyncSession) -> Source:
    """Creates and persists an inactive source to test rejection branches."""
    source = Source(
        name="Refugio Suspendido",
        type="independent_rescuer",
        municipality="Medellín",
        department="Antioquia",
        contact_email="suspendido@animales.org",
        is_active=False,
        status="pending",
    )
    db_session.add(source)
    await db_session.commit()
    await db_session.refresh(source)
    return source


@pytest_asyncio.fixture
async def source_without_email(db_session: AsyncSession) -> Source:
    """Creates an active source with no contact email to test fallback dispatch."""
    source = Source(
        name="Rescatista Sin Correo",
        type="independent_rescuer",
        municipality="Cali",
        department="Valle del Cauca",
        contact_email=None,
        is_active=True,
        status="verified",
    )
    db_session.add(source)
    await db_session.commit()
    await db_session.refresh(source)
    return source


def make_dummy_image(name: str = "test.jpg") -> tuple[str, bytes, str]:
    """A real JPEG file tuple (filename, bytes, content_type)."""
    return (name, jpeg_bytes(), "image/jpeg")


def make_starlette_request(
    method: str = "GET", path: str = "/animals/", client_host: str = "127.0.0.1"
) -> Request:
    """Creates a Starlette Request object wired with app scope for direct router invocations."""
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(b"host", b"test"), (b"accept", b"text/html")],
        "app": app,
        "client": (client_host, 12345),
    }
    return Request(scope)


# ─────────────────────────────────────────────────────────────────────────────
# 1. GET /animals/ - SEARCH LANDING PAGE
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_search_animals_page_http(app_client: AsyncClient) -> None:
    """GET /animals/ renders the main adoption landing page (index.html)."""
    response = await app_client.get("/animals/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "SOS Animales" in response.text or "adopci" in response.text.lower()


@pytest.mark.asyncio
async def test_search_animals_page_with_query_params(app_client: AsyncClient) -> None:
    """GET /animals/ gracefully accepts query params (species, department, municipality, page)."""
    response = await app_client.get(
        "/animals/?species=canino&department=Cundinamarca&municipality=Bogot%C3%A1&page=1"
    )
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")


@pytest.mark.asyncio
async def test_search_animals_page_direct_call() -> None:
    """Direct execution of search_animals_page function verifies template rendering."""
    req = make_starlette_request("GET", "/animals/")
    resp = await search_animals_page(req)
    assert resp.status_code == 200


# ─────────────────────────────────────────────────────────────────────────────
# 2. GET /animals/list - HTMX CATALOG FRAGMENT & FILTERS
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_animals_list_default_parameters(
    app_client: AsyncClient,
    active_source: Source,
    db_session: AsyncSession,
) -> None:
    """GET /animals/list without params returns available profiles grid."""
    await create_animal_profile(
        db_session,
        active_source.id,
        {"name": "Luna Default", "species": "canino", "municipality": "Bogotá"},
        "https://r2.sos-animales.org/luna.jpg",
    )

    response = await app_client.get("/animals/list")
    assert response.status_code == 200
    assert "Luna Default" in response.text
    assert "pet-grid" in response.text


@pytest.mark.asyncio
async def test_get_animals_list_filters_species_and_municipality(
    app_client: AsyncClient,
    active_source: Source,
    db_session: AsyncSession,
) -> None:
    """GET /animals/list correctly applies species and municipality filters."""
    await create_animal_profile(
        db_session,
        active_source.id,
        {"name": "Perro Bogota", "species": "canino", "municipality": "Bogotá"},
        "https://r2.sos-animales.org/p1.jpg",
    )
    await create_animal_profile(
        db_session,
        active_source.id,
        {"name": "Gato Bogota", "species": "felino", "municipality": "Bogotá"},
        "https://r2.sos-animales.org/g1.jpg",
    )

    # Filter by canine
    resp_canino = await app_client.get(
        "/animals/list?species=canino&municipality=Bogotá"
    )
    assert resp_canino.status_code == 200
    assert "Perro Bogota" in resp_canino.text
    assert "Gato Bogota" not in resp_canino.text

    # Filter by feline
    resp_felino = await app_client.get(
        "/animals/list?species=felino&municipality=Bogotá"
    )
    assert resp_felino.status_code == 200
    assert "Gato Bogota" in resp_felino.text
    assert "Perro Bogota" not in resp_felino.text


@pytest.mark.asyncio
async def test_get_animals_list_empty_results_renders_empty_state(
    app_client: AsyncClient,
) -> None:
    """GET /animals/list with no matching records returns empty state markup."""
    response = await app_client.get("/animals/list?municipality=PuebloInexistente999")
    assert response.status_code == 200
    assert "empty-state" in response.text
    assert "No encontramos peluditos con esos filtros" in response.text


@pytest.mark.asyncio
async def test_get_animals_list_direct_call_covering_line_72(
    active_source: Source,
    db_session: AsyncSession,
) -> None:
    """Direct execution of get_animals_list_htmx verifies line 72 return TemplateResponse."""
    await create_animal_profile(
        db_session,
        active_source.id,
        {"name": "Direct List Dog", "species": "canino", "municipality": "Bogotá"},
        "https://r2.test/direct.jpg",
    )
    req = make_starlette_request("GET", "/animals/list")
    resp = await get_animals_list_htmx(
        req, municipality="Bogotá", species="canino", status="available", db=db_session
    )
    assert resp.status_code == 200


# ─────────────────────────────────────────────────────────────────────────────
# 5. GET /animals/{animal_id} - DETAIL VIEW
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_animal_detail_page_success_http(
    app_client: AsyncClient,
    active_source: Source,
    db_session: AsyncSession,
) -> None:
    """GET /animals/{id} returns detailed profile with shelter source data."""
    created = await create_animal_profile(
        db_session,
        active_source.id,
        {
            "name": "Dante",
            "species": "canino",
            "municipality": "Bogotá",
            "breed": "Husky",
        },
        "https://r2.test/dante.jpg",
    )
    animal = created

    response = await app_client.get(f"/animals/{animal.id}")
    assert response.status_code == 200
    assert "Dante" in response.text
    assert active_source.name in response.text


@pytest.mark.asyncio
async def test_get_animal_detail_page_not_found_http(
    app_client: AsyncClient,
) -> None:
    """GET /animals/{id} returns 404 when animal_id does not exist."""
    response = await app_client.get("/animals/999999")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_animal_detail_page_direct_calls(
    active_source: Source,
    db_session: AsyncSession,
) -> None:
    """Direct execution of animal_detail_page covers lines 296-305."""
    created = await create_animal_profile(
        db_session,
        active_source.id,
        {"name": "Detail Direct Dog", "species": "canino", "municipality": "Bogotá"},
        "https://r2.test/detail_direct.jpg",
    )
    animal = created
    req = make_starlette_request("GET", f"/animals/{animal.id}")

    # Success (line 301)
    resp = await animal_detail_page(req, animal_id=animal.id, db=db_session)
    assert resp.status_code == 200

    # Not found raises HTTPException 404 (lines 298-299)
    with pytest.raises(HTTPException) as exc_info:
        await animal_detail_page(req, animal_id=999999, db=db_session)
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Animal no encontrado"


@pytest.mark.asyncio
async def test_post_animal_edit_not_implemented(
    app_client: AsyncClient,
) -> None:
    """POST /animals/{id}/edit returns 404 because no edit endpoint exists in animals domain."""
    response = await app_client.post("/animals/1/edit", data={"name": "New Name"})
    assert response.status_code == 404
