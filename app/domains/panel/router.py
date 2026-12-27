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

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.animals.tools import RENEWABLE, renew_animal
from app.domains.community.review import REPORT_LABELS
from app.domains.community.tools import reports_for_source
from app.domains.panel import animals, audit, campaigns, profile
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
    revoke_sessions,
    signed_source,
    start_session,
)
from app.domains.sources.models import Source
from app.domains.sources.tools import get_public_source, public_sources_query
from app.domains.sterilization.models import Campaign
from app.domains.sterilization.tools import get_freshness_status
from app.shared import demand
from app.shared.security import get_client_ip
from app.shared.signed_links import (
    LinkError,
    Purpose,
    consume_link,
    open_link,
    peek_subject,
)
from app.shared.turnstile import require_turnstile

NOTICES = {"ya-entraste": "Ya habías entrado: esta es la vista de tu panel."}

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
            "No es posible enviar enlaces en este momento. Intenta más tarde.",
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
        "Si el correo pertenece a una organización verificada, llegará un enlace "
        "de acceso. Vence en 15 minutos.",
    )


async def _gone(
    request: Request,
    db: AsyncSession,
    token: str = "",
    purpose: Purpose = Purpose.PANEL_LOGIN,
) -> Response:
    """A spent, expired or forged link.

    Someone already signed in as the very organization the link was for is sent to the panel; a session of
    a different organization is never reused silently; nobody learns whose link it was.
    """
    session = await signed_source(request, db)
    subject = await peek_subject(db, token, purpose) if token else None
    if session is not None and subject is not None:
        owner = subject
        if purpose is Purpose.ANIMAL_RENEW:
            animal = await db.get(AnimalProfile, subject)
            owner = animal.source_id if animal else -1
        if owner == session.id:
            return RedirectResponse("/panel?aviso=ya-entraste", status_code=303)
        return message(
            request,
            "Hay otra sesión abierta",
            "Este enlace no corresponde a la sesión abierta en este navegador. "
            "Sal de la sesión actual y pide un enlace nuevo con el correo de tu organización.",
            status_code=410,
            action=None,
            sign_out=True,
        )
    return message(
        request,
        "Enlace no válido",
        "Este enlace ya se usó o venció. Pide uno nuevo con el correo de tu organización.",
        status_code=410,
        action=("/panel/acceso", "Pedir un enlace nuevo"),
    )


@router.get("/entrar/{token}", response_class=HTMLResponse)
async def open_access_link(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> Response:
    try:
        await open_link(db, token, Purpose.PANEL_LOGIN)
    except LinkError:
        return await _gone(request, db, token, Purpose.PANEL_LOGIN)
    return page(request, "enter.html", token=token)


@router.post("/entrar/{token}", response_class=HTMLResponse)
async def enter_panel(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> Response:
    try:
        link = await consume_link(db, token, Purpose.PANEL_LOGIN)
    except LinkError:
        return await _gone(request, db, token, Purpose.PANEL_LOGIN)
    source = await get_public_source(db, link.subject_id)
    if source is None:
        return await _gone(request, db, token, Purpose.PANEL_LOGIN)
    audit.record(db, source.id, "login", "source", source.id)
    await db.commit()
    await demand.record(db, "panel_login")
    response = RedirectResponse("/panel", status_code=303)
    start_session(response, source)
    return response


@router.get("", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    aviso: str = "",
    source: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    owned = await db.scalars(
        select(AnimalProfile)
        .where(AnimalProfile.source_id == source.id)
        .order_by(AnimalProfile.created_at.desc())
    )
    campaigns = await db.scalars(
        select(Campaign)
        .where(Campaign.source_id == source.id)
        .order_by(Campaign.starts_at.desc())
    )
    own_animals = owned.all()
    records = campaigns.all()
    return page(
        request,
        "dashboard.html",
        notice=NOTICES.get(aviso),
        source=source,
        animals=own_animals,
        campaigns=records,
        renewable=RENEWABLE,
        reactivable=await animals.reactivable_ids(db, own_animals),
        reports=await reports_for_source(db, source.id),
        report_labels=REPORT_LABELS,
        threshold=settings.COMMUNITY_VOTE_THRESHOLD,
        hidden_campaigns={
            c.id
            for c in records
            if c.status == "scheduled" and get_freshness_status(c) == "hidden"
        },
    )


async def _renewable_animal(
    db: AsyncSession, animal_id: int, lock: bool = False
) -> AnimalProfile | None:
    """The animal of a renewal link, while it can still be renewed."""
    query = select(AnimalProfile).where(
        AnimalProfile.id == animal_id, AnimalProfile.status.in_(RENEWABLE)
    )
    if lock:
        query = query.with_for_update()
    animal: AnimalProfile | None = await db.scalar(query)
    if animal is None or await get_public_source(db, animal.source_id) is None:
        return None
    return animal


@router.get("/renovar/{token}", response_class=HTMLResponse)
async def open_renewal_link(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> Response:
    try:
        link = await open_link(db, token, Purpose.ANIMAL_RENEW)
    except LinkError:
        return await _gone(request, db, token, Purpose.ANIMAL_RENEW)
    animal = await _renewable_animal(db, link.subject_id)
    if animal is None:
        return await _gone(request, db, token, Purpose.ANIMAL_RENEW)
    return page(request, "renew.html", token=token, animal=animal.name)


@router.post("/renovar/{token}", response_class=HTMLResponse)
async def renew_from_link(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> Response:
    try:
        link = await consume_link(db, token, Purpose.ANIMAL_RENEW)
    except LinkError:
        return await _gone(request, db, token, Purpose.ANIMAL_RENEW)
    animal = await _renewable_animal(db, link.subject_id, lock=True)
    if animal is None:
        return await _gone(request, db, token, Purpose.ANIMAL_RENEW)
    renew_animal(animal)
    audit.record(db, animal.source_id, "animal_renewed", "animal", animal.id)
    await db.commit()
    return message(
        request,
        "Publicación renovada",
        f"{animal.name} sigue publicado hasta el {animal.expires_at:%d/%m/%Y}.",
    )


@router.post("/salir")
async def sign_out(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    # Also while the organization is hidden: it may be public again later
    source = await signed_source(request, db)
    if source is not None:
        await revoke_sessions(db, source.id)
        audit.record(db, source.id, "logout", "source", source.id)
        await db.commit()
    response = RedirectResponse("/panel/acceso", status_code=303)
    end_session(response)
    return response


# Included here so that they inherit the Origin check
router.include_router(animals.router)
router.include_router(campaigns.router)
router.include_router(profile.router)
