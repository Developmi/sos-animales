"""HTMX endpoints for the community domain.

- GET /community/update — render reporting form.
- POST /community/update — submit community report.
- GET /community/list — list community reports for an entity.
- POST /community/{update_id}/vote — one vote per network and browser.
"""

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.community.review import REPORT_LABELS, queue_flag_notice
from app.domains.community.schemas import NOTE_MAX, CommunityUpdateCreate
from app.domains.community.tools import (
    DuplicateVoteError,
    cast_vote,
    get_entity_updates,
    register_update,
    voted_update_ids,
)
from app.shared.errors import public_message
from app.shared.ip_privacy import (
    VOTER_COOKIE_NAME,
    get_or_create_voter_token,
    is_terms_accepted,
    verify_voter_token,
)
from app.shared.security import check_create_update_rate_limit, get_client_ip
from app.shared.templating import site_templates
from app.shared.turnstile import require_turnstile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/community", tags=["community"])

templates = site_templates(
    directory=["app/domains/community/templates", "app/shared/templates"]
)
templates.env.globals["settings"] = settings
templates.env.globals["report_labels"] = REPORT_LABELS


@router.get("/update", response_class=HTMLResponse)
async def get_update_form(
    request: Request,
    campaign_id: int | None = Query(None),
    animal_id: int | None = Query(None),
) -> HTMLResponse:
    """Return HTML fragment for the reporting form."""
    return templates.TemplateResponse(
        request=request,
        name="update_form.html",
        context={
            "campaign_id": campaign_id,
            "animal_id": animal_id,
            "note_max": NOTE_MAX,
        },
    )


@router.post(
    "/update",
    response_class=HTMLResponse,
    dependencies=[Depends(require_turnstile)],
)
async def post_update(
    request: Request,
    update_type: str = Form(...),
    note: str | None = Form(None),
    campaign_id: int | None = Form(None),
    animal_id: int | None = Form(None),
    accept_terms: bool = Form(True),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Save community report and return confirmation fragment."""
    if not is_terms_accepted(accept_terms):
        return HTMLResponse(
            content="<div style='background: #FFF1F2; border: 1px solid #FECDD3; border-radius: 8px; padding: 14px; color: #E11D48; font-size: 13px;'><strong>Consentimiento requerido:</strong> Debes aceptar la política de tratamiento de datos personales (Ley 1581 de 2012) para enviar un reporte comunitario.</div>",
            status_code=400,
        )

    client_ip = get_client_ip(request)
    voter_id, new_voter_cookie = get_or_create_voter_token(request)
    # Validate with Pydantic before delegating to tools
    try:
        CommunityUpdateCreate(
            update_type=update_type,
            note=note,
            campaign_id=campaign_id,
            animal_id=animal_id,
        )
        if not await check_create_update_rate_limit(
            client_ip,
            campaign_id=campaign_id,
            animal_id=animal_id,
            window_seconds=900,
            voter_token=voter_id,
        ):
            return HTMLResponse(
                content="<div style='background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 8px; padding: 14px; color: #B45309; font-size: 13px;'><strong>⏳ Límite alcanzado:</strong> Ya enviaste un reporte recientemente para este caso. Espera 15 minutos antes de enviar otro.</div>",
                status_code=429,
            )
        await register_update(
            db, update_type, client_ip, note, campaign_id, animal_id, voter_id
        )
    except Exception as e:
        logger.warning("Community report rejected", exc_info=True)
        message = public_message(
            e, "No fue posible registrar el reporte. Revisa los datos."
        )
        return HTMLResponse(
            content=Markup(
                "<div style='background: #FFF1F2; border: 1px solid #FECDD3; border-radius: 8px; padding: 14px; color: #E11D48; font-size: 13px;'><strong>Error de validación:</strong> {}</div>"
            ).format(message),
            status_code=400,
        )

    # Build confirmation response
    response = templates.TemplateResponse(
        request=request, name="update_confirmation.html", context={}
    )

    response.headers["HX-Trigger"] = "newCommunityUpdate"
    if new_voter_cookie is not None:
        is_secure = getattr(getattr(request, "url", None), "scheme", "http") == "https"
        response.set_cookie(
            key=VOTER_COOKIE_NAME,
            value=new_voter_cookie,
            httponly=True,
            samesite="lax",
            secure=is_secure,
            path="/",
            max_age=86400,
        )

    return response


@router.get("/list", response_class=HTMLResponse)
async def list_updates_htmx(
    request: Request,
    campaign_id: int | None = Query(None),
    animal_id: int | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Return HTML fragment with list of community reports."""
    updates = await get_entity_updates(db, campaign_id, animal_id)
    client_ip = get_client_ip(request)
    raw_cookie = (
        request.cookies.get(VOTER_COOKIE_NAME)
        if hasattr(request, "cookies") and request.cookies
        else None
    )
    voter_id = verify_voter_token(raw_cookie)

    # Identify report IDs the actor has already voted for
    voted_ids = await voted_update_ids(db, [u.id for u in updates], client_ip, voter_id)

    return templates.TemplateResponse(
        request=request,
        name="updates_list.html",
        context={
            "updates": updates,
            "threshold": settings.COMMUNITY_VOTE_THRESHOLD,
            "voted_ids": voted_ids,
        },
    )


@router.post(
    "/{update_id}/vote",
    response_class=HTMLResponse,
    dependencies=[Depends(require_turnstile)],
)
async def vote_for_update_htmx(
    request: Request,
    update_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Record vote and return updated status button."""

    # 1. Retrieve client IP and signed voter cookie token
    client_ip = get_client_ip(request)
    voter_id, new_voter_cookie = get_or_create_voter_token(request)

    # 2. One vote per network and browser, enforced by the database
    try:
        update_obj = await cast_vote(db, update_id, client_ip, voter_id)
    except DuplicateVoteError:
        return HTMLResponse(
            "<span class='vote-btn-cooldown'>Ya registraste tu voto en este reporte.</span>"
        )
    if not update_obj:
        return HTMLResponse(
            content="<span class='vote-btn-cooldown'>Reporte no encontrado</span>",
            status_code=404,
        )

    if update_obj.just_flagged:
        await queue_flag_notice(db, update_obj, background_tasks)

    response = templates.TemplateResponse(
        request=request,
        name="vote_status.html",
        context={
            "update": update_obj,
            "threshold": settings.COMMUNITY_VOTE_THRESHOLD,
            "voted_ids": [update_id],
        },
    )
    if new_voter_cookie is not None:
        is_secure = getattr(getattr(request, "url", None), "scheme", "http") == "https"
        response.set_cookie(
            key=VOTER_COOKIE_NAME,
            value=new_voter_cookie,
            httponly=True,
            samesite="lax",
            secure=is_secure,
            path="/",
            max_age=86400,
        )
    return response
