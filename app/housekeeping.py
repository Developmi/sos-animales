"""The periodic job run by the private cron: `python -m app.cli housekeeping`.

Every step is idempotent and independent: one failing does not stop the rest.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.domains.animals.models import AnimalProfile
from app.domains.animals.tools import ADOPTABLE
from app.domains.community.models import CommunityUpdate, CommunityVote
from app.domains.community.review import LINK_TTL, REPORT_LABELS, report_subject
from app.domains.community.tools import resolve_report
from app.domains.sources.models import Source
from app.domains.sources.tools import is_public_source
from app.domains.sterilization.models import Campaign
from app.shared.clock import campaign_now
from app.shared.email import send_email
from app.shared.models.signed_token import SignedToken
from app.shared.signed_links import Purpose, create_link

logger = logging.getLogger(__name__)

# Any constant works; it only has to be the same for every run
LOCK_KEY = 5_050_001
NOTICE = timedelta(days=7)
RETENTION = timedelta(days=30)

Sessions = Callable[[], AbstractAsyncContextManager[AsyncSession]]
Step = Callable[[AsyncSession, datetime, bool], Awaitable[int]]


class EmailNotSent(Exception):
    """The provider refused at least one notice."""


async def _send(
    to: str, subject: str, template: str, context: dict[str, object]
) -> bool:
    """False instead of raising, so one notice cannot stop the rest."""
    try:
        return await asyncio.to_thread(send_email, to, subject, template, context)
    except Exception:
        logger.exception("Could not send %s", template)
        return False


async def notify_expiring(db: AsyncSession, now: datetime, dry_run: bool) -> int:
    """Warn once, with a renewal link, a week before an animal expires."""
    due = (
        await db.execute(
            select(AnimalProfile, Source)
            .join(Source, AnimalProfile.source_id == Source.id)
            .where(
                is_public_source(),
                Source.contact_email.is_not(None),
                AnimalProfile.status.in_(ADOPTABLE),
                AnimalProfile.renewal_notified_at.is_(None),
                AnimalProfile.expires_at > now,
                AnimalProfile.expires_at <= now + NOTICE,
            )
        )
    ).all()
    if dry_run:
        return len(due)
    # Plain values: a rollback below expires the loaded objects
    notices = [
        (a.id, a.name, a.expires_at, s.name, str(s.contact_email)) for a, s in due
    ]
    sent = 0
    for animal_id, animal, expires, organization, address in notices:
        token = await create_link(db, Purpose.ANIMAL_RENEW, "animal", animal_id, NOTICE)
        await db.execute(
            update(AnimalProfile)
            .where(AnimalProfile.id == animal_id)
            .values(renewal_notified_at=now)
        )
        delivered = await _send(
            address,
            f"La publicación de {animal} vence pronto",
            "animal_renew",
            {
                "name": organization,
                "animal": animal,
                "expires": f"{expires:%d/%m/%Y}",
                "link": f"{settings.BASE_URL.rstrip('/')}/panel/renovar/{token}",
            },
        )
        if delivered:
            await db.commit()
            sent += 1
        else:
            await db.rollback()
    if sent < len(notices):
        raise EmailNotSent(f"{len(notices) - sent} renewal notices")
    return sent


async def _change(
    db: AsyncSession,
    model: type[AnimalProfile] | type[Campaign],
    conditions: list[ColumnElement[bool]],
    status: str,
    dry_run: bool,
) -> int:
    ids = (await db.scalars(select(model.id).where(*conditions))).all()
    if ids and not dry_run:
        await db.execute(
            update(model).where(model.id.in_(ids), *conditions).values(status=status)
        )
        await db.commit()
    return len(ids)


async def expire_animals(db: AsyncSession, now: datetime, dry_run: bool) -> int:
    conditions = [
        AnimalProfile.status.in_(ADOPTABLE),
        AnimalProfile.expires_at <= now,
    ]
    return await _change(db, AnimalProfile, conditions, "expired", dry_run)


async def finish_campaigns(db: AsyncSession, now: datetime, dry_run: bool) -> int:
    conditions = [
        Campaign.status.in_(("scheduled", "full")),
        Campaign.ends_at < campaign_now(now),
    ]
    return await _change(db, Campaign, conditions, "finished", dry_run)


async def apply_overdue_reports(db: AsyncSession, now: datetime, dry_run: bool) -> int:
    """Flagged reports nobody answered within the life of their link."""
    ids = (
        await db.scalars(
            select(CommunityUpdate.id).where(
                CommunityUpdate.status == "flagged",
                CommunityUpdate.flagged_at < now - LINK_TTL,
            )
        )
    ).all()
    if dry_run:
        return len(ids)
    applied = refused = 0
    for report_id in ids:
        # Held across the call: resolve_report marks this same instance
        report = await db.get(CommunityUpdate, report_id)
        if not await resolve_report(db, report_id, accept=True, status="auto_applied"):
            continue
        applied += 1
        if report is None or not report.changed:
            continue
        name, source = await report_subject(db, report)
        context: dict[str, object] = {
            "name": name,
            "label": REPORT_LABELS.get(report.update_type, report.update_type),
        }
        recipients = [source.contact_email if source else None, settings.ADMIN_EMAIL]
        for address in dict.fromkeys(a for a in recipients if a):
            if not await _send(
                address, f"Reporte aplicado: {name}", "report_applied", context
            ):
                refused += 1
    if refused:
        raise EmailNotSent(f"{refused} notices of applied reports")
    return applied


COMMENT_NOTICE_GAP = timedelta(minutes=30)


async def notify_pending_comments(
    db: AsyncSession, now: datetime, dry_run: bool
) -> int:
    """One summary to the administrator, at most every 30 minutes, however many comments arrive."""
    waiting = (
        await db.scalars(
            select(CommunityUpdate.id).where(
                CommunityUpdate.note_status == "pending",
                CommunityUpdate.admin_notified_at.is_(None),
            )
        )
    ).all()
    if not waiting or not settings.ADMIN_EMAIL:
        return 0
    last = await db.scalar(select(func.max(CommunityUpdate.admin_notified_at)))
    if last is not None and last > now - COMMENT_NOTICE_GAP:
        return 0
    total = (
        await db.scalar(
            select(func.count())
            .select_from(CommunityUpdate)
            .where(CommunityUpdate.note_status == "pending")
        )
    ) or 0
    if dry_run:
        return total
    context: dict[str, object] = {
        "count_text": f"{total} comentario{'s' if total != 1 else ''}",
        "link": f"{settings.BASE_URL.rstrip('/')}/admin/comentarios",
    }
    if not await _send(
        settings.ADMIN_EMAIL,
        f"{total} comentario{'s' if total != 1 else ''} por revisar",
        "comments_pending",
        context,
    ):
        raise EmailNotSent("the summary of pending comments")
    await db.execute(
        update(CommunityUpdate)
        .where(CommunityUpdate.id.in_(waiting))
        .values(admin_notified_at=now)
    )
    await db.commit()
    return total


async def _purge(
    db: AsyncSession,
    model: type[SignedToken] | type[CommunityVote],
    condition: ColumnElement[bool],
    dry_run: bool,
) -> int:
    count = await db.scalar(select(func.count()).select_from(model).where(condition))
    if count and not dry_run:
        await db.execute(delete(model).where(condition))
        await db.commit()
    return count or 0


async def purge_tokens(db: AsyncSession, now: datetime, dry_run: bool) -> int:
    before = now - RETENTION
    condition = or_(SignedToken.used_at < before, SignedToken.expires_at < before)
    return await _purge(db, SignedToken, condition, dry_run)


async def purge_votes(db: AsyncSession, now: datetime, dry_run: bool) -> int:
    resolved = select(CommunityUpdate.id).where(
        CommunityUpdate.resolved_at < now - RETENTION
    )
    return await _purge(
        db, CommunityVote, CommunityVote.update_id.in_(resolved), dry_run
    )


def _steps() -> list[tuple[str, Step]]:
    """In order. Read at call time so that each step can be replaced."""
    return [
        ("animals_notified", notify_expiring),
        ("animals_expired", expire_animals),
        ("campaigns_finished", finish_campaigns),
        ("reports_applied", apply_overdue_reports),
        ("comments_notified", notify_pending_comments),
        ("tokens_purged", purge_tokens),
        ("votes_purged", purge_votes),
    ]


def exit_code(result: dict[str, Any]) -> int:
    return 1 if result["failed"] else 0


async def run(
    now: datetime,
    dry_run: bool,
    sessions: Sessions = AsyncSessionLocal,
    lock_engine: AsyncEngine = engine,
) -> dict[str, Any]:
    """Run every step once, or nothing while another run holds the lock."""
    async with lock_engine.connect() as lock:
        if not await lock.scalar(select(func.pg_try_advisory_lock(LOCK_KEY))):
            return {"dry_run": dry_run, "locked": True, "failed": []}
        # The lock belongs to the connection, not to this transaction
        await lock.commit()
        try:
            result: dict[str, Any] = {"dry_run": dry_run, "locked": False}
            failed: list[str] = []
            for name, step in _steps():
                try:
                    async with sessions() as db:
                        result[name] = await step(db, now, dry_run)
                except Exception:
                    logger.exception("Housekeeping step %s failed", name)
                    failed.append(name)
            return result | {"failed": failed}
        finally:
            await lock.execute(select(func.pg_advisory_unlock(LOCK_KEY)))
            await lock.commit()
