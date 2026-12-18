"""Votes only flag a report; its organization confirms or rejects it."""

import asyncio
import re
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.community.tools import resolve_report
from app.domains.sources.models import Source
from app.main import app
from app.shared import email
from tests.conftest import next_ip

Sent = list[tuple[str, str, str]]


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Sent:
    sent: Sent = []

    class Recorder:
        def send(self, to: str, subject: str, text: str, html: str) -> bool:
            sent.append((to, subject, text))
            return True

    monkeypatch.setattr(email, "get_email_provider", lambda: Recorder())
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@example.org")
    monkeypatch.setattr(settings, "COMMUNITY_VOTE_THRESHOLD", 2)
    return sent


@pytest_asyncio.fixture
async def animal(db_session: AsyncSession) -> AnimalProfile:
    source = Source(
        name="Fundación Huellas",
        type="foundation",
        municipality="Bogotá",
        department="Cundinamarca",
        contact_email="huellas@example.org",
        status="verified",
        is_active=True,
    )
    db_session.add(source)
    await db_session.flush()
    pet = AnimalProfile(
        source_id=source.id,
        name="Lupe\r\nBcc: x@example.org",
        species="canino",
        foto_url="/media/l.webp",
        municipality="Bogotá",
        status="available",
    )
    db_session.add(pet)
    await db_session.commit()
    return pet


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def override() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.pop(get_db, None)


async def _report(client: AsyncClient, db: AsyncSession, animal_id: int) -> int:
    response = await client.post(
        "/community/update",
        data={"update_type": "adopted", "animal_id": str(animal_id)},
        headers={"x-forwarded-for": next_ip()},
    )
    assert response.status_code == 200
    client.cookies.clear()
    listing = await client.get(f"/community/list?animal_id={animal_id}")
    return int(re.findall(r"/community/(\d+)/vote", listing.text)[0])


async def _vote(client: AsyncClient, update_id: int) -> None:
    await client.post(
        f"/community/{update_id}/vote", headers={"x-forwarded-for": next_ip()}
    )
    client.cookies.clear()


async def _flag(client: AsyncClient, db: AsyncSession, animal_id: int) -> int:
    update_id = await _report(client, db, animal_id)
    await _vote(client, update_id)
    return update_id


def _path(outbox: Sent) -> str:
    match = re.search(r"/reportes/\S+", outbox[0][2])
    assert match
    return match[0]


async def test_the_threshold_flags_and_changes_nothing(
    client: AsyncClient,
    db_session: AsyncSession,
    animal: AnimalProfile,
    outbox: Sent,
) -> None:
    update_id = await _flag(client, db_session, animal.id)

    await db_session.refresh(animal)
    report = await db_session.get_one(CommunityUpdate, update_id)
    assert animal.status == "available"
    assert report.status == "flagged" and report.flagged_at is not None
    assert [to for to, _, _ in outbox] == ["huellas@example.org", "admin@example.org"]
    assert all("\n" not in subject and "\r" not in subject for _, subject, _ in outbox)
    assert _path(outbox)
    listing = await client.get(f"/community/list?animal_id={animal.id}")
    assert "Pendiente de confirmación" in listing.text


async def test_later_votes_do_not_send_the_email_again(
    client: AsyncClient,
    db_session: AsyncSession,
    animal: AnimalProfile,
    outbox: Sent,
) -> None:
    update_id = await _flag(client, db_session, animal.id)
    await _vote(client, update_id)

    assert len(outbox) == 2


async def test_opening_the_link_changes_nothing(
    client: AsyncClient,
    db_session: AsyncSession,
    animal: AnimalProfile,
    outbox: Sent,
) -> None:
    update_id = await _flag(client, db_session, animal.id)

    page = await client.get(_path(outbox))

    assert page.status_code == 200
    assert "Confirmar" in page.text and "Descartar" in page.text
    assert page.headers["referrer-policy"] == "no-referrer"
    await db_session.refresh(animal)
    assert animal.status == "available"
    assert (await db_session.get_one(CommunityUpdate, update_id)).status == "flagged"


@pytest.mark.parametrize(
    ("action", "report_status", "animal_status"),
    [("confirmar", "confirmed", "adopted"), ("rechazar", "rejected", "available")],
)
async def test_the_organization_decides_once(
    client: AsyncClient,
    db_session: AsyncSession,
    animal: AnimalProfile,
    outbox: Sent,
    action: str,
    report_status: str,
    animal_status: str,
) -> None:
    update_id = await _flag(client, db_session, animal.id)
    path = _path(outbox)

    done = await client.post(f"{path}/{action}")
    again = await client.post(f"{path}/confirmar")

    assert done.status_code == 200
    assert again.status_code == 410
    assert (await client.get(path)).status_code == 410
    report = await db_session.get_one(CommunityUpdate, update_id)
    await db_session.refresh(report)
    await db_session.refresh(animal)
    assert (report.status, animal.status) == (report_status, animal_status)
    assert report.resolved_at is not None


async def test_two_simultaneous_decisions_apply_once(
    engine: AsyncEngine, outbox: Sent
) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        source = Source(
            name="Fundación Carrera",
            type="foundation",
            municipality="Bogotá",
            department="Cundinamarca",
            status="verified",
        )
        db.add(source)
        await db.flush()
        pet = AnimalProfile(
            source_id=source.id,
            name="Rayo",
            species="canino",
            foto_url="/media/r.webp",
            municipality="Bogotá",
        )
        db.add(pet)
        await db.flush()
        report = CommunityUpdate(
            animal_id=pet.id, update_type="adopted", status="flagged"
        )
        db.add(report)
        await db.commit()
    try:

        async def decide(accept: bool) -> bool:
            async with sessions() as db:
                return await resolve_report(db, report.id, accept=accept)

        results = await asyncio.gather(decide(True), decide(False))

        assert sorted(results) == [False, True]
    finally:
        async with sessions() as db:
            await db.execute(
                delete(CommunityUpdate).where(CommunityUpdate.id == report.id)
            )
            await db.execute(delete(AnimalProfile).where(AnimalProfile.id == pet.id))
            await db.execute(delete(Source).where(Source.id == source.id))
            await db.commit()
