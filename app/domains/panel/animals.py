"""The signed-in organization's animals. Every query is scoped to the session."""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.animals.schemas import AnimalCreate
from app.domains.animals.tools import (
    RENEWABLE,
    create_animal_profile,
    renew_animal,
)
from app.domains.panel import audit
from app.domains.panel.models import PanelAudit
from app.domains.panel.pages import message, page
from app.domains.panel.session import panel_source
from app.domains.sources.models import Source
from app.shared import uploads
from app.shared.errors import public_message
from app.shared.geo import get_grouped_municipalities
from app.shared.media import ProcessedImage, process_image, store_images

logger = logging.getLogger(__name__)

MAX_PHOTOS = uploads.MAX_PHOTOS
CHECK_DATA = "Revisa los campos del formulario."
STATUS_ACTIONS = ("animal_retired", "animal_available", "animal_admin_status")

router = APIRouter(prefix="/animales")


async def own_animal(
    animal_id: int,
    source: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> AnimalProfile:
    """404 for anything that is not the session's, locked while it is changed."""
    animal: AnimalProfile | None = await db.scalar(
        select(AnimalProfile)
        .where(AnimalProfile.id == animal_id, AnimalProfile.source_id == source.id)
        .with_for_update()
    )
    if animal is None:
        raise HTTPException(status_code=404, detail="Animal no encontrado")
    return animal


async def animal_fields(
    name: str = Form(""),
    species: str = Form(""),
    municipality: str = Form(""),
    breed: str | None = Form(None),
    age_months: str | None = Form(None),
    size: str | None = Form(None),
    is_sterilized: bool = Form(False),
    description: str | None = Form(None),
    sexo: str | None = Form(None),
    fecha_nacimiento: str | None = Form(None),
    etapa_madurez: str | None = Form(None),
    condiciones_especiales: str | None = Form(None),
    compatible_ninos: str | None = Form(None),
    compatible_otros_animales: str | None = Form(None),
    microchip: str | None = Form(None),
    source_url: str | None = Form(None),
) -> dict[str, Any]:
    yes_no = {"true": True, "false": False}
    conditions = [c.strip() for c in (condiciones_especiales or "").split(",")]
    return {
        "name": name,
        "species": species,
        "municipality": municipality,
        "breed": breed,
        "age_months": age_months,
        "size": size,
        "is_sterilized": is_sterilized,
        "description": description,
        "sexo": sexo,
        "fecha_nacimiento": fecha_nacimiento,
        "etapa_madurez": etapa_madurez,
        "condiciones_especiales": [c for c in conditions if c] or None,
        "compatible_ninos": yes_no.get(compatible_ninos or ""),
        "compatible_otros_animales": yes_no.get(compatible_otros_animales or ""),
        "microchip": microchip,
        "source_url": source_url,
    }


def _validated(fields: dict[str, Any]) -> dict[str, Any]:
    data = AnimalCreate(**fields).model_dump()
    months = data["age_months"]
    data["age_years"] = None if months is None else months // 12
    return data


async def _lock_organization(db: AsyncSession, source_id: int) -> None:
    """Serialize name changes, so two requests cannot both find a name free."""
    await db.execute(
        select(Source.id).where(Source.id == source_id).with_for_update(key_share=True)
    )


async def _require_free_name(
    db: AsyncSession, source_id: int, name: str, animal_id: int
) -> None:
    taken = await db.scalar(
        select(AnimalProfile.id).where(
            AnimalProfile.source_id == source_id,
            AnimalProfile.name == name,
            AnimalProfile.id != animal_id,
        )
    )
    if taken:
        raise ValueError("Ya existe un animal con ese nombre para esta fuente")


def _rejected(request: Request, text: str) -> HTMLResponse:
    return message(request, "No se guardaron los cambios", text, 400)


async def _process(files: list[UploadFile], room: int) -> list[ProcessedImage]:
    """Validate and clean every photo before anything is stored."""
    uploads = [upload for upload in files if upload.filename]
    if not 1 <= len(uploads) <= room:
        raise ValueError(f"Cada animal tiene entre 1 y {MAX_PHOTOS} fotos.")
    return [await process_image(upload) for upload in uploads]


def _thumb_of(url: str) -> str | None:
    """store_images names the thumbnail after the photo."""
    return f"{url.removesuffix('.webp')}_thumb.webp" if url.endswith(".webp") else None


async def _form(
    request: Request, db: AsyncSession, animal: AnimalProfile | None
) -> HTMLResponse:
    return page(
        request,
        "animal_form.html",
        animal=animal,
        photos=[animal.foto_url, *(animal.foto_urls or [])] if animal else [],
        max_photos=MAX_PHOTOS,
        grouped_municipalities=await get_grouped_municipalities(db),
    )


def _done() -> Response:
    return RedirectResponse("/panel", status_code=303)


@router.get("/nuevo", response_class=HTMLResponse)
async def new_animal(
    request: Request,
    _: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    return await _form(request, db, None)


@router.post("")
async def create_animal(
    request: Request,
    source: Source = Depends(panel_source),
    fields: dict[str, Any] = Depends(animal_fields),
    fotos: list[UploadFile] = File([]),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        data = _validated(fields)
        images = await _process(fotos, MAX_PHOTOS)
        # Checked before storing so that a repeated name leaves no orphan files
        await _lock_organization(db, source.id)
        await _require_free_name(db, source.id, data["name"], 0)
    except ValueError as error:
        return _rejected(request, public_message(error, CHECK_DATA))
    stored = await store_images(images)
    data["foto_thumb_url"] = stored[0][1]
    data["foto_urls"] = [url for url, _ in stored[1:]] or None
    animal = await create_animal_profile(
        db, source.id, data, stored[0][0], commit=False
    )
    audit.record(db, source.id, "animal_created", "animal", animal.id)
    await db.commit()
    return _done()


@router.get("/{animal_id}", response_class=HTMLResponse)
async def edit_form(
    request: Request,
    animal: AnimalProfile = Depends(own_animal),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    return await _form(request, db, animal)


@router.post("/{animal_id}")
async def edit_animal(
    request: Request,
    animal: AnimalProfile = Depends(own_animal),
    fields: dict[str, Any] = Depends(animal_fields),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        data = _validated(fields)
        await _lock_organization(db, animal.source_id)
        await _require_free_name(db, animal.source_id, data["name"], animal.id)
    except ValueError as error:
        return _rejected(request, public_message(error, CHECK_DATA))
    del data["data_origin"]
    for field, value in data.items():
        setattr(animal, field, value)
    audit.record(db, animal.source_id, "animal_edited", "animal", animal.id)
    await db.commit()
    return _done()


@router.post("/{animal_id}/fotos")
async def add_photos(
    request: Request,
    animal: AnimalProfile = Depends(own_animal),
    fotos: list[UploadFile] = File([]),
    db: AsyncSession = Depends(get_db),
) -> Response:
    extras = animal.foto_urls or []
    try:
        images = await _process(fotos, MAX_PHOTOS - 1 - len(extras))
    except ValueError as error:
        return _rejected(request, str(error))
    stored = await store_images(images)
    animal.foto_urls = [*extras, *(url for url, _ in stored)]
    audit.record(db, animal.source_id, "photos_added", "animal", animal.id)
    await db.commit()
    return _done()


@router.post("/{animal_id}/fotos/quitar")
async def remove_photo(
    request: Request,
    animal: AnimalProfile = Depends(own_animal),
    url: str = Form(""),
    db: AsyncSession = Depends(get_db),
) -> Response:
    photos = [animal.foto_url, *(animal.foto_urls or [])]
    if url not in photos:
        raise HTTPException(status_code=404, detail="Foto no encontrada")
    if len(photos) == 1:
        return _rejected(request, "Debe quedar al menos una foto.")
    primary = animal.foto_url
    photos.remove(url)
    # ponytail: the stored file stays; purge orphans if storage ever matters
    animal.foto_url, animal.foto_urls = photos[0], photos[1:] or None
    if animal.foto_url != primary:
        animal.foto_thumb_url = _thumb_of(animal.foto_url)
    audit.record(db, animal.source_id, "photo_removed", "animal", animal.id)
    await db.commit()
    return _done()


@router.post("/{animal_id}/adoptado")
async def mark_adopted(
    animal: AnimalProfile = Depends(own_animal), db: AsyncSession = Depends(get_db)
) -> Response:
    animal.status = "adopted"
    animal.adopted_at = animal.adopted_at or datetime.now(UTC)
    audit.record(db, animal.source_id, "animal_adopted", "animal", animal.id)
    await db.commit()
    return _done()


@router.post("/{animal_id}/renovar")
async def renew(
    request: Request,
    animal: AnimalProfile = Depends(own_animal),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if animal.status not in RENEWABLE:
        return _rejected(request, "Este animal no se puede renovar.")
    renew_animal(animal)
    audit.record(db, animal.source_id, "animal_renewed", "animal", animal.id)
    await db.commit()
    return _done()


async def reactivable_ids(
    db: AsyncSession, records: Sequence[AnimalProfile]
) -> set[int]:
    """In treatment, or retired by the organization itself. Never once adopted.

    An "inactive" record counts as the organization's only while its retirement
    is newer than any status change by the admin.
    """
    rows = await db.execute(
        select(PanelAudit.entity_id, PanelAudit.action)
        .where(
            PanelAudit.entity_type == "animal",
            PanelAudit.entity_id.in_([a.id for a in records]),
            PanelAudit.action.in_(STATUS_ACTIONS),
        )
        .order_by(PanelAudit.id)
    )
    # The newest action of each animal wins
    # ponytail: pre-1.4.0 retired animals lack panel_audit entries; only admin can reactivate them
    last = {animal_id: action for animal_id, action in rows}
    return {
        a.id
        for a in records
        if a.adopted_at is None
        and (
            a.status == "in_treatment"
            or (a.status == "inactive" and last.get(a.id) == "animal_retired")
        )
    }


@router.post("/{animal_id}/disponible")
async def make_available(
    request: Request,
    animal: AnimalProfile = Depends(own_animal),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if animal.id not in await reactivable_ids(db, [animal]):
        return _rejected(request, "Este animal no se puede volver a publicar.")
    animal.status = "available"
    renew_animal(animal)
    audit.record(db, animal.source_id, "animal_available", "animal", animal.id)
    await db.commit()
    return _done()


@router.post("/{animal_id}/retirar")
async def retire(
    animal: AnimalProfile = Depends(own_animal), db: AsyncSession = Depends(get_db)
) -> Response:
    # Retiring it again must not claim a record the admin took down
    if animal.status == "inactive":
        return _done()
    if animal.status == "adopted":
        animal.adopted_at = animal.adopted_at or datetime.now(UTC)
    animal.status = "inactive"
    audit.record(db, animal.source_id, "animal_retired", "animal", animal.id)
    await db.commit()
    return _done()
