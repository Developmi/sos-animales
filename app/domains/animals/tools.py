"""Pure business logic functions for the animals domain.

- create_animal_profile: creates an animal profile linked to a shelter/rescuer source.
- list_animals_by_filters: search by municipality, species, and adoption status.
- get_animal_detail: full profile details joined with responsible source organization.
- mark_as_adopted: updates status to adopted upon valid PIN verification.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.sources.models import Source
from app.domains.sources.tools import is_public_source
from app.shared.security import generate_pin, hash_pin, verify_pin


async def create_animal_profile(
    db: AsyncSession,
    source_id: int,
    data: dict[str, Any],
    foto_url: str,
    commit: bool = True,
) -> dict[str, Any]:
    """Create animal profile entity and return it TOGETHER with the plaintext PIN."""

    existing = await db.execute(
        select(AnimalProfile).where(
            AnimalProfile.name == data["name"],
            AnimalProfile.source_id == source_id,
        )
    )
    if existing.scalar_one_or_none():
        raise ValueError("Ya existe un animal con ese nombre para esta fuente")

    raw_pin = generate_pin()
    hashed_pin = hash_pin(raw_pin)

    new_animal = AnimalProfile(
        source_id=source_id,
        name=data["name"],
        species=data["species"],
        breed=data.get("breed"),
        age_months=data.get("age_months"),
        age_years=data.get("age_years"),
        size=data.get("size"),
        foto_url=foto_url,
        foto_urls=data.get("foto_urls"),
        foto_thumb_url=data.get("foto_thumb_url"),
        is_sterilized=data.get("is_sterilized", False),
        description=data.get("description"),
        municipality=data["municipality"],
        status="available",
        pin_hash=hashed_pin,
        sexo=data.get("sexo"),
        fecha_nacimiento=data.get("fecha_nacimiento"),
        etapa_madurez=data.get("etapa_madurez"),
        condiciones_especiales=data.get("condiciones_especiales"),
        compatible_ninos=data.get("compatible_ninos"),
        compatible_otros_animales=data.get("compatible_otros_animales"),
        microchip=data.get("microchip"),
        data_origin=data.get("data_origin", "source_submitted"),
        source_url=data.get("source_url"),
    )

    db.add(new_animal)
    # With commit=False the caller adds to the same transaction and commits
    await (db.commit() if commit else db.flush())
    await db.refresh(new_animal)

    return {"animal": new_animal, "raw_pin": raw_pin}


async def mark_as_adopted(db: AsyncSession, animal_id: int, pin: str) -> bool:
    """Verify PIN and update animal status to 'adopted'."""
    result = await db.execute(
        select(AnimalProfile).where(AnimalProfile.id == animal_id)
    )
    animal = result.scalar_one_or_none()

    if not animal or not animal.pin_hash:
        return False

    if verify_pin(pin, animal.pin_hash):
        animal.status = "adopted"
        animal.adopted_at = datetime.now(UTC)
        await db.commit()
        return True

    return False


async def deactivate_animal_profile(db: AsyncSession, animal_id: int, pin: str) -> bool:
    """Verify PIN and update animal status to 'inactive'."""
    result = await db.execute(
        select(AnimalProfile).where(AnimalProfile.id == animal_id)
    )
    animal = result.scalar_one_or_none()

    if not animal or not animal.pin_hash:
        return False

    if verify_pin(pin, animal.pin_hash):
        animal.status = "inactive"
        await db.commit()
        return True

    return False


async def list_animals_by_filters(
    db: AsyncSession,
    municipality: str | None = None,
    species: str | None = None,
    status: str = "available",
    limit: int = 48,
) -> list[AnimalProfile]:
    """Retrieve catalog of animals matching filter criteria."""
    query = (
        select(AnimalProfile)
        .join(Source, AnimalProfile.source_id == Source.id)
        .where(AnimalProfile.status == status, is_public_source())
    )

    if municipality:
        query = query.where(AnimalProfile.municipality.ilike(f"%{municipality}%"))
    if species:
        species_normalized = species.lower()
        if species_normalized in ("perro", "perros", "canino"):
            query = query.where(AnimalProfile.species.in_(["canino", "perro"]))
        elif species_normalized in ("gato", "gatos", "felino"):
            query = query.where(AnimalProfile.species.in_(["felino", "gato"]))
        else:
            query = query.where(AnimalProfile.species.ilike(f"%{species}%"))

    query = query.order_by(AnimalProfile.created_at.desc()).limit(limit)

    result = await db.execute(query)
    return list(result.scalars().all())


async def get_animal_detail(db: AsyncSession, animal_id: int) -> dict[str, Any] | None:
    """Full animal profile detail joined with responsible shelter/rescuer source."""
    query = (
        select(AnimalProfile, Source)
        .join(Source, AnimalProfile.source_id == Source.id)
        .where(AnimalProfile.id == animal_id, is_public_source())
    )
    result = await db.execute(query)
    row = result.first()

    if row:
        return {"animal": row.AnimalProfile, "source": row.Source}
    return None
