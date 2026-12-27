"""Emails sent while an organization is being onboarded."""

import asyncio
import logging

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.sources.models import Source
from app.domains.sources.tools import CONFIRMATION_TTL
from app.shared.email import send_email
from app.shared.signed_links import Purpose, create_link

logger = logging.getLogger(__name__)


TYPE_LABELS = {
    "official": "Entidad oficial",
    "verified_shelter": "Refugio o albergue",
    "community": "Rescatista comunitario",
}


def _url(path: str) -> str:
    return f"{settings.BASE_URL.rstrip('/')}{path}"


def _notify(
    background: BackgroundTasks,
    source: Source,
    subject: str,
    template: str,
    **context: object,
) -> None:
    background.add_task(
        send_email,
        str(source.contact_email),
        subject,
        template,
        {"name": source.name} | context,
    )


async def send_confirmation(db: AsyncSession, source: Source) -> bool:
    """Email the confirmation link and tell whether it left.

    Anyone can register any address, so the message carries no typed text.
    """
    token = await create_link(
        db, Purpose.SOURCE_EMAIL_CONFIRM, "source", source.id, CONFIRMATION_TTL
    )
    await db.commit()
    try:
        return await asyncio.to_thread(
            send_email,
            str(source.contact_email),
            "Confirma el correo de tu organización",
            "source_confirm",
            {"link": _url(f"/sources/confirm/{token}")},
        )
    except Exception:
        logger.exception("Could not send a confirmation link")
        return False


def notify_admin_of_pending(source: Source, background: BackgroundTasks) -> None:
    if not settings.ADMIN_EMAIL:
        return
    background.add_task(
        send_email,
        settings.ADMIN_EMAIL,
        f"Organización por validar: {source.name}",
        "source_pending",
        {
            "name": source.name,
            "type": TYPE_LABELS.get(source.type, source.type),
            "municipality": source.municipality,
            "department": source.department,
            "contact_email": source.contact_email,
            "contact_whatsapp": source.contact_whatsapp,
            "contact_url": source.contact_url,
            "registered": (
                source.created_at.strftime("%d/%m/%Y") if source.created_at else ""
            ),
            "link": _url(f"/admin/sources/{source.id}/preview"),
        },
    )


def notify_verified(source: Source, background: BackgroundTasks) -> None:
    if source.contact_email:
        _notify(
            background,
            source,
            "Tu organización fue verificada",
            "source_verified",
            link=_url("/panel/acceso"),
        )


def notify_rejected(source: Source, reason: str, background: BackgroundTasks) -> None:
    if source.contact_email:
        _notify(
            background,
            source,
            "Sobre el registro de tu organización",
            "source_rejected",
            reason=reason,
        )
