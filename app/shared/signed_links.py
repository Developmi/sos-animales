"""Single-use links sent by email: signed, expiring, and spent by a POST."""

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.shared.models.signed_token import SignedToken


class Purpose(StrEnum):
    REPORT_REVIEW = "report_review"
    PANEL_LOGIN = "panel_login"
    ANIMAL_RENEW = "animal_renew"
    SOURCE_EMAIL_CONFIRM = "source_email_confirm"


class LinkError(Exception):
    """The link is forged, expired, spent or meant for something else."""


def _sign(jti: str, purpose: Purpose, expires: int) -> str:
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        f"link:{jti}:{purpose}:{expires}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def create_link(
    db: AsyncSession,
    purpose: Purpose,
    subject_type: str,
    subject_id: int,
    ttl: timedelta,
) -> str:
    """Add the token row and return the token. The caller commits."""
    expires_at = datetime.now(UTC) + ttl
    row = SignedToken(
        jti=uuid.uuid4(),
        purpose=purpose,
        subject_type=subject_type,
        subject_id=subject_id,
        expires_at=expires_at,
    )
    db.add(row)
    await db.flush()
    expires = int(expires_at.timestamp())
    return f"{row.jti.hex}.{expires}.{_sign(row.jti.hex, purpose, expires)}"


async def _load(
    db: AsyncSession, token: str, purpose: Purpose, lock: bool
) -> SignedToken:
    try:
        jti, expires_text, signature = token.split(".")
        expires = int(expires_text)
        if not hmac.compare_digest(
            signature.encode("utf-8"), _sign(jti, purpose, expires).encode("utf-8")
        ):
            raise LinkError
        key = uuid.UUID(jti)
    except ValueError as error:
        raise LinkError from error
    if expires <= datetime.now(UTC).timestamp():
        raise LinkError
    query = select(SignedToken).where(SignedToken.jti == key)
    if lock:
        query = query.with_for_update()
    row = (await db.execute(query)).scalar_one_or_none()
    if row is None or row.used_at is not None or row.purpose != purpose:
        raise LinkError
    return row


async def open_link(db: AsyncSession, token: str, purpose: Purpose) -> SignedToken:
    """Validate without spending: what a GET may do."""
    return await _load(db, token, purpose, lock=False)


async def consume_link(db: AsyncSession, token: str, purpose: Purpose) -> SignedToken:
    """Spend the link. The caller commits it together with the change it allows."""
    row = await _load(db, token, purpose, lock=True)
    row.used_at = datetime.now(UTC)
    await db.flush()
    return row


async def peek_subject(db: AsyncSession, token: str, purpose: Purpose) -> int | None:
    """Whom an authentic link was issued for, spent or expired included; nothing is spent.

    Only the signature is checked, so a forged token tells nothing. The answer is for server-side
    decisions and must never be shown to someone who does not already own that subject.
    """
    try:
        jti, expires_text, signature = token.split(".")
        expires = int(expires_text)
        if not hmac.compare_digest(
            signature.encode("utf-8"), _sign(jti, purpose, expires).encode("utf-8")
        ):
            return None
        key = uuid.UUID(jti)
    except ValueError:
        return None
    row = (
        await db.execute(select(SignedToken).where(SignedToken.jti == key))
    ).scalar_one_or_none()
    return row.subject_id if row and row.purpose == purpose else None
