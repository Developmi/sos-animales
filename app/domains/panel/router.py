"""Way in and out of the organization panel.

- GET/POST /panel/acceso — ask for an access link by email.
- GET /panel/entrar/{token} — show the button; changes nothing.
- POST /panel/entrar/{token} — spend the link and start the session.
- GET /panel — the organization's records.
- POST /panel/salir — end the session.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.panel import animals, audit, campaigns
from app.domains.panel.access import (
    LimiterUnavailable,
    allow_access_request,
    send_access_link,
)
from app.domains.panel.pages import message, page
from app.domains.panel.session import (
    end_session,
    panel_source,
    require_origin,
    session_source,
    start_session,
)
from app.domains.sources.models import Source
from app.domains.sources.tools import get_public_source, public_sources_query
from app.domains.sterilization.models import Campaign
from app.shared.security import get_client_ip
from app.shared.signed_links import LinkError, Purpose, consume_link, open_link
from app.shared.turnstile import require_turnstile

router = APIRouter(
    prefix="/panel", tags=["panel"], dependencies=[Depends(require_origin)]
)


@router.get("/acceso", response_class=HTMLResponse)
async def access_form(request: Request) -> HTMLResponse:
    return page(request, "access.html")


@router.post(
    "/acceso",
    response_class=HTMLResponse,
    dependencies=[Depends(require_turnstile)],
)
async def request_access(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(..., max_length=255),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Answer the same whether or not the address belongs to an organization."""
    address = email.strip().lower()
    try:
        allowed = await allow_access_request(get_client_ip(request), address)
    except LimiterUnavailable:
        return message(
            request,
            "Acceso no disponible",
            "No podemos enviar enlaces en este momento. Intenta más tarde.",
            503,
        )
    if not allowed:
        return message(
            request,
            "Demasiadas solicitudes",
            "Espera una hora antes de pedir otro enlace.",
            429,
        )
    sources = await db.scalars(
        public_sources_query().where(func.lower(Source.contact_email) == address)
    )
    for source in sources.all():
        await send_access_link(db, source, background_tasks)
    return message(
        request,
        "Revisa tu correo",
        "Si el correo pertenece a una organización verificada, enviamos un enlace "
        "de acceso. Vence en 15 minutos.",
    )


def _gone(request: Request) -> HTMLResponse:
    return message(
        request, "Enlace no válido", "Este enlace ya se usó o venció.", status_code=410
    )


@router.get("/entrar/{token}", response_class=HTMLResponse)
async def open_access_link(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    try:
        await open_link(db, token, Purpose.PANEL_LOGIN)
    except LinkError:
        return _gone(request)
    return page(request, "enter.html", token=token)


@router.post("/entrar/{token}", response_class=HTMLResponse)
async def enter_panel(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> Response:
    try:
        link = await consume_link(db, token, Purpose.PANEL_LOGIN)
    except LinkError:
        return _gone(request)
    source = await get_public_source(db, link.subject_id)
    if source is None:
        return _gone(request)
    audit.record(db, source.id, "login", "source", source.id)
    await db.commit()
    response = RedirectResponse("/panel", status_code=303)
    start_session(response, source.id)
    return response


@router.get("", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    source: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    animals = await db.scalars(
        select(AnimalProfile)
        .where(AnimalProfile.source_id == source.id)
        .order_by(AnimalProfile.created_at.desc())
    )
    campaigns = await db.scalars(
        select(Campaign)
        .where(Campaign.source_id == source.id)
        .order_by(Campaign.starts_at.desc())
    )
    return page(
        request,
        "dashboard.html",
        source=source,
        animals=animals.all(),
        campaigns=campaigns.all(),
    )


@router.post("/salir")
async def sign_out(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    source = await session_source(request, db)
    if source is not None:
        audit.record(db, source.id, "logout", "source", source.id)
        await db.commit()
    response = RedirectResponse("/panel/acceso", status_code=303)
    end_session(response)
    return response


# Included here so that they inherit the Origin check
router.include_router(animals.router)
router.include_router(campaigns.router)
