"""HTMX endpoints for the sources domain.

- GET /sources/register — self-registration form (with Colombian statutory privacy notice).
- POST /sources/register — submit registration, creating source in pending status.
- GET /sources — directory of active sources filtered by municipality.
- GET /sources/{id} — public shelter profile with verified badge.
"""

import logging

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Query,
    Request,
)
from fastapi.responses import HTMLResponse
from sqlalchemy import select as sql_select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.animals.tools import is_listed_animal
from app.domains.sources.models import Source
from app.domains.sources.notices import notify_admin_of_pending, send_confirmation
from app.domains.sources.schemas import SourceRegisterIn
from app.domains.sources.tools import (
    get_public_source,
    list_sources,
    register_source,
    release_registration,
)
from app.domains.sterilization.models import Campaign
from app.shared import demand
from app.shared.errors import public_message
from app.shared.geo import get_grouped_municipalities
from app.shared.ip_privacy import is_terms_accepted
from app.shared.phone import whatsapp_number
from app.shared.security import check_action_rate_limit, get_client_ip
from app.shared.signed_links import LinkError, Purpose, consume_link, open_link
from app.shared.templating import site_templates
from app.shared.turnstile import require_turnstile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sources", tags=["sources"])

# Lookup templates in sources/templates and shared/templates
templates = site_templates(
    directory=["app/domains/sources/templates", "app/shared/templates"]
)
templates.env.globals["settings"] = settings
templates.env.filters["whatsapp_number"] = whatsapp_number


@router.get("/register", response_class=HTMLResponse)
async def get_register_form(
    request: Request, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    """Render self-registration form."""
    try:
        grouped = await get_grouped_municipalities(db)
    except Exception:
        grouped = {}
    return templates.TemplateResponse(
        request=request,
        name="register_form.html",
        context={"grouped_municipalities": grouped},
    )


@router.post(
    "/register",
    response_class=HTMLResponse,
    dependencies=[Depends(require_turnstile)],
)
async def post_register_form(
    request: Request,
    name: str = Form(...),
    type: str = Form(...),
    municipality: str = Form(...),
    department: str = Form(...),
    accept_terms: bool = Form(...),  # Mandatory for data privacy compliance
    contact_email: str = Form(""),
    contact_whatsapp: str | None = Form(None),
    contact_url: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Process self-registration form and return HTMX success fragment."""
    if not is_terms_accepted(accept_terms):
        return templates.TemplateResponse(
            request=request,
            name="error_not_found.html",
            context={
                "message": "Debes aceptar el tratamiento de datos personales (Ley 1581 de 2012) para registrar una organización."
            },
            status_code=400,
        )

    client_ip = get_client_ip(request)
    if not await check_action_rate_limit(
        client_ip, "sources_register", max_attempts=10, window_seconds=900
    ):
        return templates.TemplateResponse(
            request=request,
            name="error_not_found.html",
            context={
                "message": "Demasiadas solicitudes de registro desde tu conexión. Espera 15 minutos antes de intentar de nuevo."
            },
            status_code=429,
        )

    try:
        # Map HTML form payload to Pydantic schema
        data = SourceRegisterIn(
            name=name,
            type=type,
            municipality=municipality,
            department=department,
            contact_email=contact_email,
            contact_whatsapp=contact_whatsapp,
            contact_url=contact_url,
        )
        source = await register_source(db, data)
        if not await send_confirmation(db, source):
            await release_registration(db, source)
            return templates.TemplateResponse(
                request=request,
                name="error_not_found.html",
                context={
                    "message": "No fue posible enviar el correo de confirmación. Intenta de nuevo."
                },
                status_code=503,
            )
        await demand.record(db, "source_registration")
    except Exception as e:
        logger.warning("Source registration failed", exc_info=True)
        message = public_message(
            e,
            "No fue posible registrar la organización. Revisa los datos: el correo de contacto es obligatorio y debe ser válido.",
        )
        return templates.TemplateResponse(
            request=request,
            name="error_not_found.html",
            context={"message": message},
            status_code=400,
        )

    # HTMX replaces form with confirmation message
    return templates.TemplateResponse(
        request=request, name="register_success.html", context={"name": name}
    )


def _link_page(
    request: Request, status_code: int = 200, **context: object
) -> HTMLResponse:
    response = templates.TemplateResponse(
        request=request,
        name="confirm_email.html",
        context=context,
        status_code=status_code,
    )
    # The token is in the URL, so it must not travel to other sites
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/confirm/{token}", response_class=HTMLResponse)
async def open_confirmation(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    try:
        link = await open_link(db, token, Purpose.SOURCE_EMAIL_CONFIRM)
    except LinkError:
        return _link_page(request, 410, state="gone")
    source = await db.get(Source, link.subject_id)
    if source is None or source.status != "unconfirmed":
        return _link_page(request, 410, state="gone")
    return _link_page(request, state="open", token=token, name=source.name)


@router.post("/confirm/{token}", response_class=HTMLResponse)
async def confirm_email(
    request: Request,
    token: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    try:
        link = await consume_link(db, token, Purpose.SOURCE_EMAIL_CONFIRM)
    except LinkError:
        return _link_page(request, 410, state="gone")
    source = await db.get(Source, link.subject_id, with_for_update=True)
    if source is None or source.status != "unconfirmed":
        return _link_page(request, 410, state="gone")
    source.status = "pending"
    await db.commit()
    notify_admin_of_pending(source, background_tasks)
    return _link_page(request, state="done")


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def list_sources_view(
    request: Request,
    municipality: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Directory of active sources with optional municipality filter."""
    sources = await list_sources(db, municipality)
    return templates.TemplateResponse(
        request=request,
        name="source_list.html",
        context={"sources": sources, "municipality": municipality},
    )


@router.get("/{source_id}", response_class=HTMLResponse)
async def get_source_profile(
    request: Request, source_id: int, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    """Public profile view for an organization or shelter."""
    source = await get_public_source(db, source_id)

    if not source:
        raise HTTPException(status_code=404, detail="Fuente no encontrada")

    # Fetch campaigns and animals belonging to this source
    camps_result = await db.execute(
        sql_select(Campaign)
        .where(Campaign.source_id == source_id)
        .order_by(Campaign.starts_at.desc())
    )
    campaigns = list(camps_result.scalars().all())

    animals_result = await db.execute(
        sql_select(AnimalProfile)
        .where(AnimalProfile.source_id == source_id, is_listed_animal())
        .order_by(AnimalProfile.created_at.desc())
    )
    animals = list(animals_result.scalars().all())

    return templates.TemplateResponse(
        request=request,
        name="source_profile.html",
        context={
            "source": source,
            "campaigns": campaigns,
            "animals": animals,
        },
    )
