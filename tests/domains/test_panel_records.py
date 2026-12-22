"""What a signed-in organization can do with its own animals and campaigns."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import jwt
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.community.tools import resolve_report
from app.domains.panel.models import PanelAudit
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from app.domains.sterilization.tools import find_nearby_campaigns
from app.main import app
from tests.conftest import ORIGIN, Sent, jpeg_bytes, make_source, sign_in

ANIMAL = {
    "name": "Lupe",
    "species": "canino",
    "municipality": "Bogotá",
}
CAMPAIGN = {
    "title": "Jornada de prueba",
    "municipality": "Bogotá",
    "address": "Calle 50 # 10-20",
    "starts_at": "2099-03-01T09:30",
    "species": ["canino"],
    "is_free": "true",
}


@pytest.fixture(autouse=True)
def geocoder(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    fake = AsyncMock(return_value=(4.6, -74.1))
    monkeypatch.setattr("app.domains.sterilization.tools.geocode_address", fake)
    return fake


@pytest_asyncio.fixture
async def source(db_session: AsyncSession, panel_client: AsyncClient) -> Source:
    mine = await make_source(db_session)
    await sign_in(panel_client, db_session, mine)
    return mine


def _photos(count: int = 1) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("fotos", (f"{i}.jpg", jpeg_bytes(), "image/jpeg")) for i in range(count)]


async def _create(client: AsyncClient, photos: int = 1, **changes: Any) -> Any:
    return await client.post(
        "/panel/animales",
        data=ANIMAL | changes,
        files=_photos(photos),
        headers=ORIGIN,
    )


async def _animals(db: AsyncSession, source_id: int) -> list[AnimalProfile]:
    result = await db.scalars(
        select(AnimalProfile).where(AnimalProfile.source_id == source_id)
    )
    return list(result.all())


async def _campaigns(db: AsyncSession, source_id: int) -> list[Campaign]:
    result = await db.scalars(select(Campaign).where(Campaign.source_id == source_id))
    return list(result.all())


async def _actions(db: AsyncSession, source_id: int) -> list[tuple[str, str, int]]:
    result = await db.execute(
        select(PanelAudit.action, PanelAudit.entity_type, PanelAudit.entity_id)
        .where(PanelAudit.source_id == source_id, PanelAudit.action != "login")
        .order_by(PanelAudit.id)
    )
    return [(row[0], row[1], row[2]) for row in result.all()]


@pytest.mark.asyncio
async def test_create_animal_processes_the_photos(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    form = await panel_client.get("/panel/animales/nuevo")
    assert form.status_code == 200
    assert 'action="/panel/animales"' in form.text
    response = await _create(
        panel_client,
        photos=2,
        age_months="30",
        is_sterilized="true",
        condiciones_especiales="ciega, senior",
        compatible_ninos="false",
        source_id="999999",
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/panel"
    [animal] = await _animals(db_session, source.id)
    assert (animal.name, animal.age_years, animal.status) == ("Lupe", 2, "available")
    assert animal.condiciones_especiales == ["ciega", "senior"]
    assert animal.compatible_ninos is False and animal.is_sterilized is True
    assert animal.foto_thumb_url and animal.foto_thumb_url.endswith("_thumb.webp")
    assert animal.foto_urls and len(animal.foto_urls) == 1
    stored = Path(settings.MEDIA_LOCAL_DIR) / Path(animal.foto_url).name
    assert stored.read_bytes()[8:12] == b"WEBP"
    assert await _actions(db_session, source.id) == [
        ("animal_created", "animal", animal.id)
    ]


@pytest.mark.parametrize(
    ("changes", "photos"),
    [
        ({}, 0),
        ({}, 6),
        ({"species": "ave"}, 1),
        ({"name": ""}, 1),
        ({"source_url": "javascript:alert(1)"}, 1),
    ],
)
@pytest.mark.asyncio
async def test_invalid_animal_is_not_stored(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    changes: dict[str, str],
    photos: int,
) -> None:
    response = await _create(panel_client, photos=photos, **changes)
    assert response.status_code == 400
    assert await _animals(db_session, source.id) == []
    assert not Path(settings.MEDIA_LOCAL_DIR).exists()


@pytest.mark.asyncio
async def test_bad_photo_and_duplicate_name_are_refused(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    bad = await panel_client.post(
        "/panel/animales",
        data=ANIMAL,
        files=[("fotos", ("a.jpg", b"<html>", "image/jpeg"))],
        headers=ORIGIN,
    )
    assert bad.status_code == 400
    assert (await _create(panel_client)).status_code == 303
    again = await _create(panel_client)
    assert again.status_code == 400
    assert "Ya existe un animal con ese nombre" in again.text
    assert len(await _animals(db_session, source.id)) == 1


@pytest.mark.asyncio
async def test_edit_every_field_and_escape_it(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    await _create(panel_client, description="vieja")
    [animal] = await _animals(db_session, source.id)
    name = "<img src=x onerror=alert(1)>"
    changes = {
        "name": name,
        "species": "felino",
        "municipality": "Cali",
        "breed": "criollo",
        "age_months": "5",
        "size": "mediano",
        "sexo": "hembra",
        "fecha_nacimiento": "2024-01-02",
        "etapa_madurez": "joven",
        "compatible_otros_animales": "true",
        "microchip": "ABC123",
        "source_url": "https://example.org/caso",
    }
    response = await panel_client.post(
        f"/panel/animales/{animal.id}", data=changes, headers=ORIGIN
    )
    assert response.status_code == 303
    await db_session.refresh(animal)
    assert (animal.name, animal.species, animal.municipality) == (
        name,
        "felino",
        "Cali",
    )
    assert (animal.breed, animal.age_months, animal.age_years) == ("criollo", 5, 0)
    assert (animal.size, animal.sexo, animal.etapa_madurez) == (
        "mediano",
        "hembra",
        "joven",
    )
    assert str(animal.fecha_nacimiento) == "2024-01-02"
    assert animal.compatible_otros_animales is True
    assert animal.microchip == "ABC123"
    assert animal.source_url == "https://example.org/caso"
    assert animal.description is None
    assert animal.status == "available"
    assert (await _actions(db_session, source.id))[-1] == (
        "animal_edited",
        "animal",
        animal.id,
    )
    for path in ("/panel", f"/panel/animales/{animal.id}", f"/animals/{animal.id}"):
        shown = await panel_client.get(path)
        assert shown.status_code == 200
        assert name not in shown.text
        assert "&lt;img src=x" in shown.text

    invalid = await panel_client.post(
        f"/panel/animales/{animal.id}",
        data=changes | {"species": "ave"},
        headers=ORIGIN,
    )
    assert invalid.status_code == 400
    await _create(panel_client)
    taken = await panel_client.post(
        f"/panel/animales/{animal.id}",
        data=changes | {"name": "Lupe"},
        headers=ORIGIN,
    )
    assert taken.status_code == 400
    await db_session.refresh(animal)
    assert (animal.name, animal.species) == (name, "felino")


@pytest.mark.asyncio
async def test_add_and_remove_photos_within_one_to_five(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    await _create(panel_client)
    [animal] = await _animals(db_session, source.id)
    base = f"/panel/animales/{animal.id}/fotos"

    async def remove(url: str) -> int:
        response = await panel_client.post(
            f"{base}/quitar", data={"url": url}, headers=ORIGIN
        )
        await db_session.refresh(animal)
        return response.status_code

    async def add(count: int) -> int:
        response = await panel_client.post(base, files=_photos(count), headers=ORIGIN)
        await db_session.refresh(animal)
        return response.status_code

    first = animal.foto_url
    assert await remove(first) == 400
    assert await add(5) == 400
    assert animal.foto_urls is None
    assert await add(4) == 303
    assert len(animal.foto_urls or []) == 4
    assert await add(1) == 400
    second = (animal.foto_urls or [""])[0]
    assert await remove(first) == 303
    assert animal.foto_url == second
    assert animal.foto_thumb_url == second.replace(".webp", "_thumb.webp")
    last = (animal.foto_urls or [""])[-1]
    assert await remove(last) == 303
    assert last not in (animal.foto_urls or [])
    assert len(animal.foto_urls or []) == 2
    assert await remove("/media/someone-else.webp") == 404
    assert [a for a, _, _ in await _actions(db_session, source.id)] == [
        "animal_created",
        "photos_added",
        "photo_removed",
        "photo_removed",
    ]


@pytest.mark.asyncio
async def test_mark_adopted_and_retire(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    await _create(panel_client)
    [animal] = await _animals(db_session, source.id)
    for action, status in (("adoptado", "adopted"), ("retirar", "inactive")):
        response = await panel_client.post(
            f"/panel/animales/{animal.id}/{action}", headers=ORIGIN
        )
        assert response.status_code == 303
        await db_session.refresh(animal)
        assert animal.status == status
    assert animal.adopted_at is not None
    assert [a for a, _, _ in await _actions(db_session, source.id)][1:] == [
        "animal_adopted",
        "animal_retired",
    ]


@pytest.mark.parametrize("status", ["inactive", "in_treatment"])
@pytest.mark.asyncio
async def test_retired_or_in_treatment_animal_goes_back_to_available(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    status: str,
) -> None:
    await _create(panel_client)
    [animal] = await _animals(db_session, source.id)
    if status == "inactive":
        await _act(panel_client, animal.id, "retirar")
        await db_session.refresh(animal)
    animal.status = status
    animal.expires_at = datetime.now(UTC) - timedelta(days=1)
    animal.renewal_notified_at = datetime.now(UTC)
    await db_session.commit()
    path = f"/panel/animales/{animal.id}/disponible"
    assert path in (await panel_client.get("/panel")).text

    response = await panel_client.post(path, headers=ORIGIN)
    assert response.status_code == 303
    await db_session.refresh(animal)
    assert animal.status == "available"
    assert animal.renewal_notified_at is None
    assert animal.expires_at > datetime.now(UTC) + timedelta(days=59)
    assert (await _actions(db_session, source.id))[-1] == (
        "animal_available",
        "animal",
        animal.id,
    )


@pytest.mark.parametrize(
    "actions", [("adoptado",), ("adoptado", "retirar")], ids=["adopted", "retired"]
)
@pytest.mark.asyncio
async def test_adopted_animal_stays_adopted(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    actions: tuple[str, ...],
) -> None:
    await _create(panel_client)
    [animal] = await _animals(db_session, source.id)
    for action in actions:
        await panel_client.post(f"/panel/animales/{animal.id}/{action}", headers=ORIGIN)
    await db_session.refresh(animal)
    before = animal.status
    path = f"/panel/animales/{animal.id}/disponible"
    assert path not in (await panel_client.get("/panel")).text

    response = await panel_client.post(path, headers=ORIGIN)
    assert response.status_code == 400
    await db_session.refresh(animal)
    assert animal.status == before
    recorded = [a for a, _, _ in await _actions(db_session, source.id)]
    assert "animal_available" not in recorded


@pytest.mark.asyncio
async def test_editing_a_campaign_confirms_it_again(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    await panel_client.post("/panel/jornadas", data=CAMPAIGN, headers=ORIGIN)
    [campaign] = await _campaigns(db_session, source.id)
    old = datetime.now(UTC) - timedelta(days=30)
    campaign.created_at = campaign.last_confirmed_at = old
    await db_session.commit()

    refused = await panel_client.post(
        f"/panel/jornadas/{campaign.id}",
        data=CAMPAIGN | {"species": []},
        headers=ORIGIN,
    )
    assert refused.status_code == 400
    await db_session.refresh(campaign)
    assert campaign.last_confirmed_at == old

    await panel_client.post(
        f"/panel/jornadas/{campaign.id}", data=CAMPAIGN, headers=ORIGIN
    )
    await db_session.refresh(campaign)
    assert campaign.last_confirmed_at is not None
    assert campaign.last_confirmed_at > datetime.now(UTC) - timedelta(minutes=1)
    assert "oculta al público" not in (await panel_client.get("/panel")).text


@pytest.mark.asyncio
async def test_campaign_date_is_compared_with_the_colombian_clock(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    now = datetime.now(timezone(timedelta(hours=-5))).replace(second=0, microsecond=0)
    past = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
    soon = (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")

    refused = await panel_client.post(
        "/panel/jornadas", data=CAMPAIGN | {"starts_at": past}, headers=ORIGIN
    )
    assert refused.status_code == 400
    response = await panel_client.post(
        "/panel/jornadas", data=CAMPAIGN | {"starts_at": soon}, headers=ORIGIN
    )
    assert response.status_code == 303
    # Stored and shown as typed, as before
    [campaign] = await _campaigns(db_session, source.id)
    assert campaign.starts_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M") == soon
    form = await panel_client.get(f"/panel/jornadas/{campaign.id}")
    assert f'value="{soon}"' in form.text


@pytest.mark.asyncio
async def test_campaign_is_published_and_the_admin_told(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    outbox: Sent,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@example.org")
    form = await panel_client.get("/panel/jornadas/nueva")
    assert 'action="/panel/jornadas"' in form.text
    response = await panel_client.post(
        "/panel/jornadas", data=CAMPAIGN | {"capacity": "20"}, headers=ORIGIN
    )
    assert response.status_code == 303
    [campaign] = await _campaigns(db_session, source.id)
    assert (campaign.status, campaign.capacity, campaign.lat) == ("scheduled", 20, 4.6)
    assert campaign.starts_at == datetime(2099, 3, 1, 9, 30, tzinfo=UTC)
    [(to, subject, text)] = outbox
    assert to == "admin@example.org"
    assert "Jornada de prueba" in subject
    assert f"/sterilization/campaigns/{campaign.id}" in text
    public = await panel_client.get(f"/sterilization/campaigns/{campaign.id}")
    assert public.status_code == 200
    assert await _actions(db_session, source.id) == [
        ("campaign_created", "campaign", campaign.id)
    ]


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ""},
        {"starts_at": "2000-01-01T10:00"},
        {"starts_at": "mañana"},
        {"species": []},
        {"species": ["ave"]},
        {"address": ""},
        {"booking_url": "javascript:alert(1)"},
    ],
)
@pytest.mark.asyncio
async def test_invalid_campaign_is_not_stored(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    outbox: Sent,
    changes: dict[str, Any],
) -> None:
    response = await panel_client.post(
        "/panel/jornadas", data=CAMPAIGN | changes, headers=ORIGIN
    )
    assert response.status_code == 400
    assert await _campaigns(db_session, source.id) == []
    assert outbox == []


@pytest.mark.asyncio
async def test_edit_and_cancel_a_campaign(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    geocoder: AsyncMock,
) -> None:
    await panel_client.post("/panel/jornadas", data=CAMPAIGN, headers=ORIGIN)
    [campaign] = await _campaigns(db_session, source.id)
    form = await panel_client.get(f"/panel/jornadas/{campaign.id}")
    assert 'value="2099-03-01T09:30"' in form.text

    geocoder.return_value = (3.4, -76.5)
    changes = CAMPAIGN | {
        "title": "Jornada nueva",
        "address": "Carrera 1 # 2-3",
        "requirements": "Ayuno",
        "booking_url": "https://example.org/cupos",
    }
    response = await panel_client.post(
        f"/panel/jornadas/{campaign.id}", data=changes, headers=ORIGIN
    )
    assert response.status_code == 303
    await db_session.refresh(campaign)
    assert (campaign.title, campaign.lat, campaign.requirements) == (
        "Jornada nueva",
        3.4,
        "Ayuno",
    )
    assert campaign.booking_url == "https://example.org/cupos"

    await panel_client.post(
        "/panel/jornadas", data=CAMPAIGN | {"title": "Otra"}, headers=ORIGIN
    )
    taken = await panel_client.post(
        f"/panel/jornadas/{campaign.id}",
        data=changes | {"title": "Otra"},
        headers=ORIGIN,
    )
    assert taken.status_code == 400

    cancelled = await panel_client.post(
        f"/panel/jornadas/{campaign.id}/cancelar", headers=ORIGIN
    )
    assert cancelled.status_code == 303
    await db_session.refresh(campaign)
    assert (campaign.status, campaign.title) == ("cancelled", "Jornada nueva")
    actions = [
        a for a, _, i in await _actions(db_session, source.id) if i == campaign.id
    ]
    assert actions == ["campaign_created", "campaign_edited", "campaign_cancelled"]


@pytest_asyncio.fixture
async def theirs(db_session: AsyncSession) -> AsyncGenerator[tuple[int, int], None]:
    other = await make_source(db_session, contact_email="otra@example.org")
    animal = AnimalProfile(
        source_id=other.id,
        name="Ajeno",
        species="canino",
        foto_url="/media/a.webp",
        foto_urls=["/media/b.webp"],
        municipality="Bogotá",
    )
    campaign = Campaign(
        source_id=other.id,
        title="Ajena",
        municipality="Bogotá",
        starts_at=datetime.now(UTC) + timedelta(days=3),
        species=["canino"],
    )
    db_session.add_all([animal, campaign])
    await db_session.commit()
    yield animal.id, campaign.id


def _record_paths(method: str) -> list[str]:
    return [
        path
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/panel/") and "{" in path and "token" not in path
        if method in operations
    ]


@pytest.mark.asyncio
async def test_records_of_another_organization_do_not_exist(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    theirs: tuple[int, int],
) -> None:
    animal_id, campaign_id = theirs
    posts = _record_paths("post")
    assert len(_record_paths("get")) == 2 and len(posts) == 9
    for method in ("get", "post"):
        for template in _record_paths(method):
            for ids in ((animal_id, campaign_id), (999999, 999999)):
                path = template.format(animal_id=ids[0], campaign_id=ids[1])
                response = await panel_client.request(
                    method,
                    path,
                    data=ANIMAL | CAMPAIGN | {"url": "/media/b.webp"},
                    files=_photos() if path.endswith("/fotos") else None,
                    headers=ORIGIN,
                )
                assert response.status_code == 404, (method, path)
    animal = await db_session.get(AnimalProfile, animal_id, populate_existing=True)
    campaign = await db_session.get(Campaign, campaign_id, populate_existing=True)
    assert animal and (animal.name, animal.status, animal.foto_urls) == (
        "Ajeno",
        "available",
        ["/media/b.webp"],
    )
    assert campaign and (campaign.title, campaign.status) == ("Ajena", "scheduled")
    assert await _actions(db_session, source.id) == []
    dashboard = await panel_client.get("/panel")
    assert "Ajeno" not in dashboard.text and "Ajena" not in dashboard.text


@pytest.mark.asyncio
async def test_every_panel_route_needs_origin_and_session(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    theirs: tuple[int, int],
) -> None:
    before = await db_session.scalar(select(func.count()).select_from(AnimalProfile))
    public = (
        "/panel/acceso",
        "/panel/entrar/{token}",
        "/panel/renovar/{token}",
        "/panel/salir",
    )
    for template, operations in app.openapi()["paths"].items():
        if not template.startswith("/panel") or template in public:
            continue
        path = template.format(animal_id=theirs[0], campaign_id=theirs[1])
        for method in operations:
            data = ANIMAL | CAMPAIGN | {"url": "/media/b.webp"}
            files = _photos()
            anonymous = await panel_client.request(
                method, path, data=data, files=files, headers=ORIGIN
            )
            assert anonymous.status_code == 303, (method, path)
            assert anonymous.headers["location"] == "/panel/acceso"
            if method == "post":
                foreign = await panel_client.request(
                    method, path, data=data, files=files
                )
                assert foreign.status_code == 403, path
    after = await db_session.scalar(select(func.count()).select_from(AnimalProfile))
    assert after == before


async def _act(client: AsyncClient, animal_id: int, action: str) -> int:
    response = await client.post(
        f"/panel/animales/{animal_id}/{action}", headers=ORIGIN
    )
    return response.status_code


async def _admin_sets(client: AsyncClient, animal_id: int, status: str) -> None:
    token = jwt.encode({"sub": "admin"}, settings.JWT_SECRET, algorithm="HS256")
    response = await client.post(
        f"/admin/animals/{animal_id}/edit",
        data=ANIMAL | {"status": status},
        headers={"Cookie": f"access_token={token}"} | ORIGIN,
    )
    assert response.status_code == 303


async def _published(
    client: AsyncClient, db: AsyncSession, source: Source
) -> AnimalProfile:
    await _create(client)
    [animal] = await _animals(db, source.id)
    return animal


@pytest.mark.asyncio
async def test_an_adoption_recorded_by_the_admin_cannot_be_undone(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    animal = await _published(panel_client, db_session, source)
    await _admin_sets(panel_client, animal.id, "adopted")
    await db_session.refresh(animal)
    adopted_at = animal.adopted_at
    assert adopted_at is not None
    await _admin_sets(panel_client, animal.id, "adopted")
    await db_session.refresh(animal)
    assert animal.adopted_at == adopted_at

    await _act(panel_client, animal.id, "retirar")
    assert await _act(panel_client, animal.id, "disponible") == 400


@pytest.mark.asyncio
async def test_retiring_an_adoption_without_a_date_keeps_it_adopted(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    animal = await _published(panel_client, db_session, source)
    animal.status = "adopted"
    await db_session.commit()
    await _act(panel_client, animal.id, "retirar")
    assert await _act(panel_client, animal.id, "disponible") == 400
    await db_session.refresh(animal)
    assert (animal.status, animal.adopted_at is None) == ("inactive", False)


@pytest.mark.parametrize(
    "history, allowed",
    [
        (("admin:inactive",), False),
        (("retirar", "admin:inactive"), True),
        (("retirar", "admin:available", "admin:inactive"), False),
        (("admin:inactive", "retirar"), False),
        (("retirar", "disponible", "admin:inactive"), False),
    ],
)
@pytest.mark.asyncio
async def test_only_the_organizations_own_retirement_can_be_undone(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    source: Source,
    history: tuple[str, ...],
    allowed: bool,
) -> None:
    animal = await _published(panel_client, db_session, source)
    for step in history:
        if step.startswith("admin:"):
            await _admin_sets(panel_client, animal.id, step.removeprefix("admin:"))
        else:
            await _act(panel_client, animal.id, step)
    path = f"/panel/animales/{animal.id}/disponible"
    assert (path in (await panel_client.get("/panel")).text) is allowed
    assert await _act(panel_client, animal.id, "disponible") == (
        303 if allowed else 400
    )
    await db_session.refresh(animal)
    assert animal.status == ("available" if allowed else "inactive")


@pytest.mark.asyncio
async def test_a_campaign_is_searchable_until_its_colombian_start_time(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    now = datetime.now(timezone(timedelta(hours=-5)))
    soon = (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    await panel_client.post(
        "/panel/jornadas", data=CAMPAIGN | {"starts_at": soon}, headers=ORIGIN
    )
    [campaign] = await _campaigns(db_session, source.id)
    found = await find_nearby_campaigns(db_session, limit=10_000)
    assert campaign.id in [c.id for c in found]

    campaign.starts_at = (now - timedelta(hours=1)).replace(tzinfo=UTC)
    await db_session.commit()
    found = await find_nearby_campaigns(db_session, limit=10_000)
    assert campaign.id not in [c.id for c in found]


@pytest.mark.asyncio
async def test_a_report_on_an_undated_adoption_does_not_allow_republishing(
    panel_client: AsyncClient, db_session: AsyncSession, source: Source
) -> None:
    animal = await _published(panel_client, db_session, source)
    animal.status = "adopted"
    report = CommunityUpdate(
        animal_id=animal.id, update_type="in_treatment", status="flagged"
    )
    db_session.add(report)
    await db_session.commit()
    assert await resolve_report(db_session, report.id, accept=True)
    assert await _act(panel_client, animal.id, "disponible") == 400
