"""HTMX endpoints for the animals domain.

- GET /animals/new — moved to the organization panel.
- GET /animals — catalog search filtered by municipality/species/status.
- GET /animals/{id} — detailed animal profile.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.tools import get_animal_detail, list_animals_by_filters

router = APIRouter(prefix="/animals", tags=["animals"])

templates = Jinja2Templates(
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

    return templates.TemplateResponse(
        request=request,
        name="profile_detail.html",
        context={"animal": detail["animal"], "source": detail["source"]},
    )
