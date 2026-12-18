"""What the organization shows about itself. Name and municipality are admin only."""

import re

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.panel import audit
from app.domains.panel.pages import message, page
from app.domains.panel.session import panel_source
from app.domains.sources.models import Source
from app.shared.media import store_logo

MAX_DESCRIPTION = 1000
WHATSAPP = re.compile(r"\+?[0-9][0-9 -]{6,19}")

router = APIRouter(prefix="/perfil")


@router.get("", response_class=HTMLResponse)
async def profile_form(
    request: Request, source: Source = Depends(panel_source)
) -> HTMLResponse:
    return page(request, "profile.html", source=source, max_description=MAX_DESCRIPTION)


@router.post("")
async def save_profile(
    request: Request,
    description: str = Form(""),
    contact_whatsapp: str = Form(""),
    logo: UploadFile | None = File(None),
    source: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> Response:
    # Browsers post line breaks as two characters; count them as one
    text = description.replace("\r\n", "\n").strip()
    phone = contact_whatsapp.strip()
    try:
        if len(text) > MAX_DESCRIPTION:
            raise ValueError(
                f"La descripción admite hasta {MAX_DESCRIPTION} caracteres."
            )
        if phone and not WHATSAPP.fullmatch(phone):
            raise ValueError("Escribe el número de WhatsApp solo con dígitos.")
        logo_url = await store_logo(logo) if logo and logo.filename else None
    except ValueError as error:
        return message(request, "No se guardaron los cambios", str(error), 400)
    source.description = text or None
    source.contact_whatsapp = phone or None
    if logo_url:
        source.logo_url = logo_url
    audit.record(db, source.id, "profile_edited", "source", source.id)
    await db.commit()
    return RedirectResponse("/panel", status_code=303)
