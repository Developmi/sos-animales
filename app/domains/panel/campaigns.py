"""The signed-in organization's campaigns. Every query is scoped to the session."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.panel import audit
from app.domains.panel.pages import message, page
from app.domains.panel.session import panel_source
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from app.domains.sterilization.schemas import CampaignCreate
from app.domains.sterilization.tools import create_new_campaign, update_campaign
from app.shared.email import send_email
from app.shared.errors import public_message
from app.shared.field_rules import ADDRESS_MAX, ADDRESS_MIN
from app.shared.geo import get_grouped_municipalities

CHECK_DATA = "Revisa los datos de la jornada."
SPECIES = {"canino", "felino"}

router = APIRouter(prefix="/jornadas")


async def own_campaign(
    campaign_id: int,
    source: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> Campaign:
    """404 for anything that is not the session's."""
    campaign: Campaign | None = await db.scalar(
        select(Campaign)
        .where(Campaign.id == campaign_id, Campaign.source_id == source.id)
        .with_for_update()
    )
    if campaign is None:
        raise HTTPException(status_code=404, detail="Jornada no encontrada")
    return campaign


async def campaign_fields(
    title: str = Form(""),
    municipality: str = Form(""),
    address: str = Form(""),
    starts_at: str = Form(""),
    species: list[str] = Form([]),
    capacity: str | None = Form(None),
    is_free: bool = Form(False),
    requirements: str | None = Form(None),
    booking_url: str | None = Form(None),
    source_url: str | None = Form(None),
) -> dict[str, Any]:
    return {
        "title": title,
        "municipality": municipality,
        "address": address.strip(),
        "starts_at": starts_at,
        "species": species,
        "capacity": capacity,
        "is_free": is_free,
        "requirements": requirements,
        "booking_url": booking_url,
        "source_url": source_url,
    }


def _validated(fields: dict[str, Any]) -> tuple[dict[str, Any], str]:
    data = dict(fields)
    address = data.pop("address")
    if not ADDRESS_MIN <= len(address) <= ADDRESS_MAX:
        raise ValueError("Escribe la dirección de la jornada.")
    if not data["species"] or set(data["species"]) - SPECIES:
        raise ValueError("Selecciona las especies que atiende la jornada.")
    campaign = CampaignCreate(**data).model_dump()
    # Times are kept as typed, labelled UTC, like the rest of the application
    if campaign["starts_at"].tzinfo is None:
        campaign["starts_at"] = campaign["starts_at"].replace(tzinfo=UTC)
    return campaign, address


def _rejected(request: Request, error: ValueError) -> HTMLResponse:
    return message(
        request, "No se guardaron los cambios", public_message(error, CHECK_DATA), 400
    )


async def _form(
    request: Request, db: AsyncSession, campaign: Campaign | None
) -> HTMLResponse:
    starts_at: datetime | None = campaign.starts_at if campaign else None
    return page(
        request,
        "campaign_edit.html",
        campaign=campaign,
        starts_at=starts_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")
        if starts_at
        else "",
        grouped_municipalities=await get_grouped_municipalities(db),
    )


def _done() -> Response:
    return RedirectResponse("/panel", status_code=303)


@router.get("/nueva", response_class=HTMLResponse)
async def new_campaign(
    request: Request,
    _: Source = Depends(panel_source),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    return await _form(request, db, None)


@router.post("")
async def publish_campaign(
    request: Request,
    background_tasks: BackgroundTasks,
    source: Source = Depends(panel_source),
    fields: dict[str, Any] = Depends(campaign_fields),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        data, address = _validated(fields)
        campaign = await create_new_campaign(db, source.id, data, address, commit=False)
    except ValueError as error:
        return _rejected(request, error)
    audit.record(db, source.id, "campaign_created", "campaign", campaign.id)
    await db.commit()
    if settings.ADMIN_EMAIL:
        background_tasks.add_task(
            send_email,
            settings.ADMIN_EMAIL,
            f"Nueva jornada publicada: {campaign.title}",
            "campaign_published",
            {
                "title": campaign.title,
                "source": source.name,
                "link": f"{settings.BASE_URL.rstrip('/')}"
                f"/sterilization/campaigns/{campaign.id}",
            },
        )
    return _done()


@router.get("/{campaign_id}", response_class=HTMLResponse)
async def edit_form(
    request: Request,
    campaign: Campaign = Depends(own_campaign),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    return await _form(request, db, campaign)


@router.post("/{campaign_id}")
async def edit_campaign(
    request: Request,
    campaign: Campaign = Depends(own_campaign),
    fields: dict[str, Any] = Depends(campaign_fields),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        data, address = _validated(fields)
        await update_campaign(db, campaign, data, address)
    except ValueError as error:
        return _rejected(request, error)
    # The owner just reviewed it, so it counts as confirmed
    campaign.last_confirmed_at = datetime.now(UTC)
    audit.record(db, campaign.source_id, "campaign_edited", "campaign", campaign.id)
    await db.commit()
    return _done()


@router.post("/{campaign_id}/cancelar")
async def cancel_campaign(
    campaign: Campaign = Depends(own_campaign), db: AsyncSession = Depends(get_db)
) -> Response:
    campaign.status = "cancelled"
    audit.record(db, campaign.source_id, "campaign_cancelled", "campaign", campaign.id)
    await db.commit()
    return _done()
