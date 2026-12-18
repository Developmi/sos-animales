"""Integration tests for the public animal catalog.

Covers filtering by species, municipality and adoption status.
"""

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.animals.tools import create_animal_profile
from app.domains.sources.models import Source
from app.main import app


@pytest_asyncio.fixture
async def app_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def shelter_source(db_session: AsyncSession) -> Source:
    source = Source(
        name="Albergue Huellitas",
        type="verified_shelter",
        municipality="Bogotá",
        department="Cundinamarca",
        contact_email="huellitas@sos-animales.org",
        contact_whatsapp="+573119876543",
        is_active=True,
        status="verified",
    )
    db_session.add(source)
    await db_session.commit()
    await db_session.refresh(source)
    return source


@pytest.mark.asyncio
async def test_animals_catalog_filters_species_and_municipality(
    app_client: AsyncClient,
    shelter_source: Source,
    db_session: AsyncSession,
) -> None:
    """HTMX fragment /animals/list filters properly by municipality and species."""
    await create_animal_profile(
        db_session,
        shelter_source.id,
        {"name": "Firulais Bogota", "species": "canino", "municipality": "Bogotá"},
        "https://ejemplo.com/firu.jpg",
    )
    await create_animal_profile(
        db_session,
        shelter_source.id,
        {"name": "Michi Bogota", "species": "felino", "municipality": "Bogotá"},
        "https://ejemplo.com/michi.jpg",
    )
    await create_animal_profile(
        db_session,
        shelter_source.id,
        {"name": "Toby Medellin", "species": "canino", "municipality": "Medellín"},
        "https://ejemplo.com/toby.jpg",
    )

    # Filter by canine species
    res_canino = await app_client.get("/animals/list?species=canino")
    assert res_canino.status_code == 200
    assert "Firulais Bogota" in res_canino.text
    assert "Toby Medellin" in res_canino.text
    assert "Michi Bogota" not in res_canino.text

    # Filter by Medellin municipality
    res_medellin = await app_client.get("/animals/list?municipality=Medellín")
    assert res_medellin.status_code == 200
    assert "Toby Medellin" in res_medellin.text
    assert "Firulais Bogota" not in res_medellin.text
    assert "Michi Bogota" not in res_medellin.text

    # Filter by canine species + Bogota municipality
    res_canino_bogota = await app_client.get(
        "/animals/list?species=canino&municipality=Bogotá"
    )
    assert res_canino_bogota.status_code == 200
    assert "Firulais Bogota" in res_canino_bogota.text
    assert "Toby Medellin" not in res_canino_bogota.text
    assert "Michi Bogota" not in res_canino_bogota.text


@pytest.mark.asyncio
async def test_animals_catalog_filter_by_status(
    app_client: AsyncClient,
    shelter_source: Source,
    db_session: AsyncSession,
) -> None:
    """The /animals/list catalog allows filtering by status (available vs adopted)."""
    await create_animal_profile(
        db_session,
        shelter_source.id,
        {"name": "Disponible Uno", "species": "canino", "municipality": "Bogotá"},
        "https://ejemplo.com/disp1.jpg",
    )
    p2 = await create_animal_profile(
        db_session,
        shelter_source.id,
        {"name": "Adoptado Dos", "species": "felino", "municipality": "Bogotá"},
        "https://ejemplo.com/adopt2.jpg",
    )

    # Mark second animal as adopted
    adopted_animal = p2
    adopted_animal.status = "adopted"
    await db_session.commit()

    # By default status='available' should not include adopted animal
    res_default = await app_client.get("/animals/list")
    assert res_default.status_code == 200
    assert "Disponible Uno" in res_default.text
    assert "Adoptado Dos" not in res_default.text

    # Requesting status='adopted' should list only the adopted animal
    res_adopted = await app_client.get("/animals/list?status=adopted")
    assert res_adopted.status_code == 200
    assert "Adoptado Dos" in res_adopted.text
    assert "Disponible Uno" not in res_adopted.text
