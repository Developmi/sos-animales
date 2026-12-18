"""Emails sent while an organization is being onboarded."""

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.sources.models import Source
from app.domains.sources.tools import CONFIRMATION_TTL
from app.shared.email import send_email
from app.shared.signed_links import Purpose, create_link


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


async def send_confirmation(
    db: AsyncSession, source: Source, background: BackgroundTasks
) -> None:
    token = await create_link(
        db, Purpose.SOURCE_EMAIL_CONFIRM, "source", source.id, CONFIRMATION_TTL
    )
    await db.commit()
    _notify(
        background,
        source,
        "Confirma el correo de tu organización",
        "source_confirm",
        link=_url(f"/sources/confirm/{token}"),
    )


def notify_admin_of_pending(source: Source, background: BackgroundTasks) -> None:
    if not settings.ADMIN_EMAIL:
        return
    background.add_task(
        send_email,
        settings.ADMIN_EMAIL,
        f"Organización por validar: {source.name}",
        "source_pending",
        {"name": source.name, "link": _url("/admin/sources?status=pending")},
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
