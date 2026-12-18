"""Single-use signed links sent by email."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.shared.signed_links import (
    LinkError,
    Purpose,
    consume_link,
    create_link,
    open_link,
)

TTL = timedelta(hours=72)


async def _token(db: AsyncSession, ttl: timedelta = TTL) -> str:
    token = await create_link(db, Purpose.REPORT_REVIEW, "community_update", 7, ttl)
    await db.commit()
    return token


async def test_open_does_not_spend_the_link(db_session: AsyncSession) -> None:
    token = await _token(db_session)

    for _ in range(2):
        row = await open_link(db_session, token, Purpose.REPORT_REVIEW)
        assert (row.subject_type, row.subject_id, row.used_at) == (
            "community_update",
            7,
            None,
        )


async def test_a_link_is_spent_once(db_session: AsyncSession) -> None:
    token = await _token(db_session)
    await consume_link(db_session, token, Purpose.REPORT_REVIEW)
    await db_session.commit()

    for action in (open_link, consume_link):
        with pytest.raises(LinkError):
            await action(db_session, token, Purpose.REPORT_REVIEW)


async def test_expired_wrong_purpose_and_forged_links_are_refused(
    db_session: AsyncSession,
) -> None:
    expired = await _token(db_session, timedelta(seconds=-1))
    good = await _token(db_session)
    jti, expires, signature = good.split(".")
    forged = [
        f"{uuid.uuid4().hex}.{expires}.{signature}",
        f"{jti}.{int(expires) + 60}.{signature}",
        f"{jti}.{expires}.{'0' * len(signature)}",
        "garbage",
        f"{jti}.not-a-number.{signature}",
        f"{jti}.{expires}.ñ",
    ]

    for token in [expired, *forged]:
        with pytest.raises(LinkError):
            await open_link(db_session, token, Purpose.REPORT_REVIEW)
    with pytest.raises(LinkError):
        await open_link(db_session, good, Purpose.PANEL_LOGIN)
