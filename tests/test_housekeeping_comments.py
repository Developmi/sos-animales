"""The administrator gets one grouped notice about waiting comments, never one per comment."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.community.tools import register_update
from tests.conftest import Sent, make_source
from tests.test_housekeeping import admin as admin  # noqa: F401  (autouse fixture)
from tests.test_housekeeping import run, sent_to

ADMIN = "admin@example.org"


async def _comment(db: AsyncSession, animal_id: int, n: int) -> CommunityUpdate:
    return await register_update(
        db, "wrong_info", f"198.51.100.{n}", note=f"Comentario {n}", animal_id=animal_id
    )


async def _animal(db: AsyncSession) -> int:
    source = await make_source(db)
    animal = AnimalProfile(
        name="Michi",
        species="felino",
        municipality="Zzhouse",
        source_id=source.id,
        foto_url="/media/x.webp",
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    db.add(animal)
    await db.commit()
    return animal.id


@pytest.mark.asyncio
async def test_many_comments_make_one_email_and_no_repeat(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    animal_id = await _animal(db_session)
    for n in range(10, 13):
        await _comment(db_session, animal_id, n)
    result = await run(db_session, engine)
    assert result["comments_notified"] >= 3
    mail = [t for t in sent_to(outbox, ADMIN) if "comentario" in t]
    assert len(mail) == 1
    assert "/admin/comentarios" in mail[0]
    assert "Comentario 10" not in mail[0]  # the text never travels by email
    await run(db_session, engine)
    assert (
        len([t for t in sent_to(outbox, ADMIN) if "comentarios por revisar" in t]) == 1
    )


@pytest.mark.asyncio
async def test_new_comments_wait_for_the_thirty_minute_gap(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    animal_id = await _animal(db_session)
    await _comment(db_session, animal_id, 20)
    await run(db_session, engine)
    before = len(sent_to(outbox, ADMIN))
    await _comment(db_session, animal_id, 21)
    await run(db_session, engine)
    assert len(sent_to(outbox, ADMIN)) == before  # too soon
    await db_session.execute(
        update(CommunityUpdate)
        .values(admin_notified_at=datetime.now(UTC) - timedelta(minutes=45))
        .where(CommunityUpdate.admin_notified_at.is_not(None))
    )
    await db_session.commit()
    await run(db_session, engine)
    assert len(sent_to(outbox, ADMIN)) == before + 1


@pytest.mark.asyncio
async def test_a_dry_run_neither_sends_nor_marks(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    animal_id = await _animal(db_session)
    report = await _comment(db_session, animal_id, 30)
    result = await run(db_session, engine, dry_run=True)
    assert result["comments_notified"] >= 1
    assert sent_to(outbox, ADMIN) == []
    await db_session.refresh(report)
    assert report.admin_notified_at is None
