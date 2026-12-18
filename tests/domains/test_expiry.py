"""Animals expire, organizations renew them, and expired ones leave public pages."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.community.tools import apply_update, register_update
from app.domains.panel.models import PanelAudit
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from app.shared.signed_links import Purpose, create_link
from tests.conftest import ORIGIN, make_source, next_ip, sign_in


def days(number: int) -> datetime:
    return datetime.now(UTC) + timedelta(days=number)


async def make_animal(
    db: AsyncSession, source: Source, **changes: object
) -> AnimalProfile:
    values: dict[str, object] = {
        "source_id": source.id,
        "name": f"Animal {next_ip()}",
        "species": "canino",
        "municipality": "Zzexpiry",
        "foto_url": "/media/x.webp",
    }
    animal = AnimalProfile(**(values | changes))
    db.add(animal)
    await db.commit()
    return animal


@pytest.mark.asyncio
async def test_new_animals_expire_after_sixty_days(db_session: AsyncSession) -> None:
    animal = await make_animal(db_session, await make_source(db_session))
    assert days(59) < animal.expires_at <= days(60)


HIDDEN = [
    {"status": "inactive"},
    {"status": "expired"},
    {"status": "available", "expires_at": days(-1)},
    {"status": "in_treatment", "expires_at": days(-1)},
]


@pytest.mark.parametrize("changes", HIDDEN)
@pytest.mark.asyncio
async def test_retired_or_expired_animals_leave_public_pages(
    panel_client: AsyncClient, db_session: AsyncSession, changes: dict[str, object]
) -> None:
    source = await make_source(db_session)
    animal = await make_animal(db_session, source, **changes)
    status = str(changes["status"])

    assert (await panel_client.get(f"/animals/{animal.id}")).status_code == 404
    profile = await panel_client.get(f"/sources/{source.id}")
    assert animal.name not in profile.text
    listing = await panel_client.get(f"/animals/list?status={status}")
    assert animal.name not in listing.text
    with pytest.raises(ValueError):
        await register_update(db_session, "adopted", next_ip(), animal_id=animal.id)


@pytest.mark.asyncio
async def test_adopted_animals_do_not_expire(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    animal = await make_animal(
        db_session, source, status="adopted", expires_at=days(-30)
    )
    assert (await panel_client.get(f"/animals/{animal.id}")).status_code == 200
    assert animal.name in (await panel_client.get(f"/sources/{source.id}")).text


@pytest.mark.parametrize("status", ["inactive", "expired"])
@pytest.mark.asyncio
async def test_a_report_cannot_bring_back_a_retired_or_expired_animal(
    db_session: AsyncSession, status: str
) -> None:
    source = await make_source(db_session)
    animal = await make_animal(db_session, source, status=status)
    report = CommunityUpdate(animal_id=animal.id, update_type="in_treatment")
    await apply_update(db_session, report)
    assert animal.status == status


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("available", "available"),
        ("expired", "available"),
        ("in_treatment", "in_treatment"),
    ],
)
@pytest.mark.asyncio
async def test_panel_renew_adds_sixty_days_from_today(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    before: str,
    after: str,
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    animal = await make_animal(
        db_session,
        source,
        status=before,
        expires_at=days(-3),
        renewal_notified_at=days(-10),
    )
    dashboard = await panel_client.get("/panel")
    assert f"/panel/animales/{animal.id}/renovar" in dashboard.text

    response = await panel_client.post(
        f"/panel/animales/{animal.id}/renovar", headers=ORIGIN
    )
    assert response.status_code == 303
    await db_session.refresh(animal)
    assert animal.status == after
    assert days(59) < animal.expires_at <= days(60)
    assert animal.renewal_notified_at is None
    actions = await db_session.scalars(
        select(PanelAudit.action).where(PanelAudit.entity_id == animal.id)
    )
    assert "animal_renewed" in actions.all()


@pytest.mark.parametrize("status", ["adopted", "inactive"])
@pytest.mark.asyncio
async def test_adopted_or_retired_animals_are_not_renewed(
    panel_client: AsyncClient, db_session: AsyncSession, status: str
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    animal = await make_animal(db_session, source, status=status, expires_at=days(1))
    response = await panel_client.post(
        f"/panel/animales/{animal.id}/renovar", headers=ORIGIN
    )
    assert response.status_code == 400
    await db_session.refresh(animal)
    assert animal.status == status
    assert animal.expires_at < days(2)


async def _renew_link(db: AsyncSession, animal: AnimalProfile) -> str:
    token = await create_link(
        db, Purpose.ANIMAL_RENEW, "animal", animal.id, timedelta(days=7)
    )
    await db.commit()
    return f"/panel/renovar/{token}"


@pytest.mark.asyncio
async def test_renew_link_changes_nothing_until_posted_and_works_once(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    animal = await make_animal(db_session, source, expires_at=days(5))
    link = await _renew_link(db_session, animal)

    shown = await panel_client.get(link)
    assert shown.status_code == 200
    assert animal.name in shown.text
    assert shown.headers["cache-control"] == "no-store"
    await db_session.refresh(animal)
    assert animal.expires_at < days(6)

    assert (await panel_client.post(link)).status_code == 403
    assert (await panel_client.post(link, headers=ORIGIN)).status_code == 200
    await db_session.refresh(animal)
    assert animal.expires_at > days(59)
    assert (await panel_client.post(link, headers=ORIGIN)).status_code == 410
    assert (await panel_client.get(link)).status_code == 410


@pytest.mark.parametrize("changes", [{"status": "adopted"}, {"status": "inactive"}])
@pytest.mark.asyncio
async def test_renew_link_is_useless_once_the_animal_left(
    panel_client: AsyncClient, db_session: AsyncSession, changes: dict[str, object]
) -> None:
    source = await make_source(db_session)
    animal = await make_animal(db_session, source, expires_at=days(5), **changes)
    link = await _renew_link(db_session, animal)
    assert (await panel_client.get(link)).status_code == 410
    assert (await panel_client.post(link, headers=ORIGIN)).status_code == 410
    await db_session.refresh(animal)
    assert animal.expires_at < days(6)


@pytest.mark.asyncio
async def test_panel_lists_campaigns_hidden_from_the_public_for_staleness(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    title = f"Jornada vieja {next_ip()}"
    db_session.add(
        Campaign(
            source_id=source.id,
            title=title,
            municipality="Zzexpiry",
            starts_at=days(30),
            species=["canino"],
            created_at=days(-40),
        )
    )
    await db_session.commit()

    public = await panel_client.get("/sterilization/search?municipality=Zzexpiry")
    assert title not in public.text
    dashboard = await panel_client.get("/panel")
    assert title in dashboard.text
    assert "oculta al público" in dashboard.text
