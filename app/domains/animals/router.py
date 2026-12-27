"""HTMX endpoints for the animals domain.

- GET /animals/new — moved to the organization panel.
- GET /animals — catalog search filtered by municipality/species/status.
- GET /animals/{id} — detailed animal profile.
"""

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.tools import get_animal_detail, list_animals_by_filters
from app.shared import demand
from app.shared.phone import whatsapp_number
from app.shared.templating import site_templates

router = APIRouter(prefix="/animals", tags=["animals"])

templates = site_templates(
    directory=["app/domains/animals/templates", "app/shared/templates"]
)
templates.env.globals["settings"] = settings


@router.get("/", response_class=HTMLResponse)
async def search_animals_page(request: Request) -> HTMLResponse:
    """Render base search landing page for animals in adoption."""
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@router.get("/list", response_class=HTMLResponse)
async def get_animals_list_htmx(
    request: Request,
    municipality: str | None = Query(None),
    species: str | None = Query(None),
    status: str = Query("available"),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """HTMX fragment returning the profile grid."""
    animals = await list_animals_by_filters(db, municipality, species, status=status)
    # The catalog's first load sends no filters; that is a visit, not a search
    if municipality is not None or species is not None:
        dimension = await demand.search_dimension(db, municipality, species)
        await demand.record(db, "search", dimension)
        if not animals:
            await demand.record(db, "search_empty", dimension)

    return templates.TemplateResponse(
        request=request, name="profile_list.html", context={"animals": animals}
    )


@router.get("/new")
async def new_animal_form() -> RedirectResponse:
    return RedirectResponse("/panel/acceso", status_code=303)


@router.get("/{animal_id}", response_class=HTMLResponse)
async def animal_detail_page(
    request: Request, animal_id: int, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    """Detailed profile view for an animal."""
    detail = await get_animal_detail(db, animal_id)

    if not detail:
        raise HTTPException(status_code=404, detail="Animal no encontrado")

    await demand.record(db, "animal_view", str(animal_id))
    return templates.TemplateResponse(
        request=request,
        name="profile_detail.html",
        context={"animal": detail["animal"], "source": detail["source"]},
    )


@router.get("/{animal_id}/contactar")
async def contact_organization(
    animal_id: int,
    canal: Literal["whatsapp", "email"],
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Count the click and send the visitor to the organization's channel."""
    detail = await get_animal_detail(db, animal_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Animal no encontrado")
    animal, source = detail["animal"], detail["source"]
    text = (
        f"Hola, vi a {animal.name} en SOS Animales Colombia "
        "y deseo iniciar el proceso de adopción"
    )
    target = None
    if canal == "whatsapp":
        number = whatsapp_number(source.contact_whatsapp or "")
        if number:
            target = f"https://wa.me/{number}?text={quote(text)}"
    elif source.contact_email:
        subject = quote(f"Adopción de {animal.name}")
        target = f"mailto:{quote(source.contact_email, safe='@')}?subject={subject}"
    if target is None:
        raise HTTPException(status_code=404, detail="Canal no disponible")
    await demand.record(db, "contact_click", str(animal_id))
    return RedirectResponse(target, status_code=302)
