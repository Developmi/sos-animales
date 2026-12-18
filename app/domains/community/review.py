"""A flagged report: telling the organization and recording its answer."""

from datetime import timedelta

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from app.shared.email import send_email
from app.shared.signed_links import Purpose, create_link

LINK_TTL = timedelta(hours=72)
REPORT_LABELS = {
    "confirmed": "información confirmada",
    "full": "sin cupos",
    "cancelled": "jornada cancelada",
    "wrong_info": "datos erróneos",
    "adopted": "adoptado",
    "in_treatment": "en tratamiento",
}


async def report_subject(
    db: AsyncSession, report: CommunityUpdate
) -> tuple[str, Source | None]:
    """The name of the reported record and the organization that owns it."""
    record: AnimalProfile | Campaign | None
    if report.animal_id is not None:
        record = await db.get(AnimalProfile, report.animal_id)
        name = record.name if record else ""
    else:
        record = await db.get(Campaign, report.campaign_id)
        name = record.title if record else ""
    source = await db.get(Source, record.source_id) if record else None
    return name, source


async def queue_flag_notice(
    db: AsyncSession, report: CommunityUpdate, background: BackgroundTasks
) -> None:
    """Email the review link to the organization, with a copy to the admin."""
    name, source = await report_subject(db, report)
    recipients = [
        address
        for address in (source.contact_email if source else None, settings.ADMIN_EMAIL)
        if address
    ]
    if not recipients:
        return
    token = await create_link(
        db, Purpose.REPORT_REVIEW, "community_update", report.id, LINK_TTL
    )
    await db.commit()
    context: dict[str, object] = {
        "name": name,
        "label": REPORT_LABELS.get(report.update_type, report.update_type),
        "link": f"{settings.BASE_URL.rstrip('/')}/reportes/{token}",
    }
    for address in dict.fromkeys(recipients):
        background.add_task(
            send_email,
            address,
            f"Reporte pendiente de confirmación: {name}",
            "report_flagged",
            context,
        )
