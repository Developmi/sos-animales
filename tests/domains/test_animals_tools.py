"""Tests for animals domain tools and business logic.

Covers:
- create_animal_profile: profile creation with photo.
- list_animals_by_filters: filters by municipality, species, and status.
- get_animal_detail: detail retrieval with source relationship.
"""

from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.tools import (
    create_animal_profile,
    get_animal_detail,
    list_animals_by_filters,
)
from app.domains.sources.models import Source

# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def sample_source(db_session: AsyncSession) -> Source:
    source = Source(
        name="Refugio Adopciones Test",
        type="verified_shelter",
        status="verified",
        municipality="Bogotá",
        department="Cundinamarca",
    )
    db_session.add(source)
    await db_session.commit()
    await db_session.refresh(source)
    return source


# ── TC-01: Create animal profile ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_animal_profile_returns_the_animal(
    db_session: AsyncSession,
    sample_source: Source,
) -> None:
    """Creating a profile returns the animal entity."""
    data = {
        "name": "Luna",
        "species": "canino",
        "municipality": "Bogotá",
        "breed": "Criollo",
        "age_years": 2,
        "size": "mediano",
        "is_sterilized": False,
        "description": "Muy juguetona",
    }
    result = await create_animal_profile(
        db_session, sample_source.id, data, "https://ejemplo.com/foto.jpg"
    )

    assert result.name == "Luna"
    assert result.species == "canino"
    assert result.status == "available"


# ── TC-02: Create profile with governance fields ─────────────────────────────


@pytest.mark.asyncio
async def test_create_animal_profile_with_data_governance_fields(
    db_session: AsyncSession,
    sample_source: Source,
) -> None:
    """Data governance fields (SDD-07) are properly persisted."""
    data = {
        "name": "Tom",
        "species": "felino",
        "municipality": "Medellín",
        "sexo": "macho",
        "fecha_nacimiento": date(2023, 6, 15),
        "etapa_madurez": "joven",
        "condiciones_especiales": ["ciego"],
        "compatible_ninos": True,
        "compatible_otros_animales": False,
        "microchip": "900123456789012",
        "data_origin": "official_authorized",
        "source_url": "https://datos.gov.co/animal/1",
    }
    result = await create_animal_profile(
        db_session, sample_source.id, data, "https://ejemplo.com/foto.jpg"
    )
    animal = result

    assert animal.sexo == "macho"
    assert animal.etapa_madurez == "joven"
    assert animal.condiciones_especiales == ["ciego"]
    assert animal.compatible_ninos
    assert animal.data_origin == "official_authorized"


# ── TC-03: List animals by municipality ──────────────────────────────────────


@pytest.mark.asyncio
async def test_list_animals_by_municipality(
    db_session: AsyncSession,
    sample_source: Source,
) -> None:
    """Filtering by municipality returns only animals within that municipality."""
    data_bog = {
        "name": "Bogotano",
        "species": "canino",
        "municipality": "Bogotá",
    }
    data_med = {
        "name": "Medellinés",
        "species": "felino",
        "municipality": "Medellín",
    }
    await create_animal_profile(
        db_session, sample_source.id, data_bog, "https://ejemplo.com/1.jpg"
    )
    await create_animal_profile(
        db_session, sample_source.id, data_med, "https://ejemplo.com/2.jpg"
    )

    results = await list_animals_by_filters(db_session, municipality="Bogotá")
    assert len(results) >= 1
    assert all("Bogotá" in a.municipality for a in results)


# ── TC-04: List animals by species ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_animals_by_species(
    db_session: AsyncSession,
    sample_source: Source,
) -> None:
    """Filtering by species returns only animals of that species."""
    data = {
        "name": "Canino Test",
        "species": "canino",
        "municipality": "Bogotá",
    }
    await create_animal_profile(
        db_session, sample_source.id, data, "https://ejemplo.com/foto.jpg"
    )

    results = await list_animals_by_filters(db_session, species="canino")
    assert all(a.species == "canino" for a in results)


# ── TC-05: List animals without results ───────────────────────────────────────


@pytest.mark.asyncio
async def test_list_animals_no_results(
    db_session: AsyncSession,
) -> None:
    """Filter without matches returns empty list."""
    results = await list_animals_by_filters(db_session, municipality="inexistente")
    assert results == []


# ── TC-09: Animal detail ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_animal_detail_returns_animal_and_source(
    db_session: AsyncSession,
    sample_source: Source,
) -> None:
    """get_animal_detail returns animal and associated source."""
    data = {
        "name": "Detallado",
        "species": "canino",
        "municipality": "Cali",
    }
    result = await create_animal_profile(
        db_session, sample_source.id, data, "https://ejemplo.com/foto.jpg"
    )
    animal_id = result.id

    detail = await get_animal_detail(db_session, animal_id)
    assert detail is not None
    assert detail["animal"].id == animal_id
    assert detail["source"].id == sample_source.id


# ── TC-10: Nonexistent animal detail ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_animal_detail_not_found(
    db_session: AsyncSession,
) -> None:
    """Non-existent ID returns None."""
    detail = await get_animal_detail(db_session, 99999)
    assert detail is None


@pytest.mark.asyncio
async def test_create_animal_profile_with_age_months(
    db_session: AsyncSession, sample_source: Source
) -> None:
    """Animal profile correctly stores age_months for puppies/kittens."""
    data = {
        "name": "Cachorrito Toby",
        "species": "canino",
        "breed": "Criollo",
        "age_months": 3,
        "age_years": 0,
        "size": "pequeno",
        "is_sterilized": False,
        "description": "Cachorro juguetón de 3 meses rescatado.",
        "municipality": "Medellín",
    }
    result = await create_animal_profile(
        db_session, sample_source.id, data, "https://placeholder.com/toby.jpg"
    )
    animal = result
    assert animal.id is not None
    assert animal.age_months == 3
    assert animal.name == "Cachorrito Toby"
