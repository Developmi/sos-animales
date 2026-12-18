"""Demand is counted per day, without anything about who did it."""

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.sources.models import Source
from app.main import app
from app.shared import demand
from app.shared.models.demand import DemandDaily
from app.shared.models.location import Department, Municipality
from tests.conftest import make_source, next_ip, sign_in


async def count(db: AsyncSession, metric: str, dimension: str = "") -> int:
    query = select(DemandDaily.count).where(
        DemandDaily.day == demand.today(),
        DemandDaily.metric == metric,
        DemandDaily.dimension == dimension,
    )
    return await db.scalar(query) or 0


async def redirect(path: str) -> tuple[int, str]:
    """Status and Location of a GET; httpx refuses to parse a mailto redirect."""
    route, _, query = path.partition("?")
    scope = {
        "type": "http",
        "method": "GET",
        "path": route,
        "raw_path": route.encode(),
        "query_string": query.encode(),
        "headers": [],
        "scheme": "http",
        "server": ("test", 80),
        "client": ("127.0.0.1", 1),
        "root_path": "",
    }
    start: dict[str, Any] = {}

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.start":
            start.update(message)

    await app(scope, receive, send)
    headers = dict(start["headers"])
    return start["status"], headers.get(b"location", b"").decode()


async def animal_of(db: AsyncSession, **source_changes: object) -> AnimalProfile:
    source = await make_source(db, **source_changes)
    animal = AnimalProfile(
        source_id=source.id,
        name=f"Animal {next_ip()}",
        species="canino",
        municipality="Bogotá",
        foto_url="/media/a.webp",
    )
    db.add(animal)
    await db.commit()
    return animal


@pytest.mark.asyncio
async def test_each_view_adds_one(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    animal = await animal_of(db_session)
    for _ in range(2):
        assert (await panel_client.get(f"/animals/{animal.id}")).status_code == 200
    assert await count(db_session, "animal_view", str(animal.id)) == 2


@pytest.mark.parametrize(
    ("channel", "target"),
    [
        ("whatsapp", "https://wa.me/573001112233?text="),
        ("email", "mailto:huellas@example.org?subject="),
    ],
)
@pytest.mark.asyncio
async def test_contact_click_is_counted_and_redirected(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    channel: str,
    target: str,
) -> None:
    animal = await animal_of(db_session, contact_whatsapp="300 111-2233")
    page = (await panel_client.get(f"/animals/{animal.id}")).text
    link = f"/animals/{animal.id}/contactar?canal={channel}"
    assert link in page and "wa.me" not in page

    status, location = await redirect(link)
    assert status == 302
    assert location.startswith(target)
    assert await count(db_session, "contact_click", str(animal.id)) == 1


@pytest.mark.parametrize(
    ("changes", "channel", "code"),
    [
        ({}, "whatsapp", 404),
        ({"contact_whatsapp": "3001112233"}, "sms", 422),
        ({"status": "pending"}, "email", 404),
    ],
)
@pytest.mark.asyncio
async def test_no_click_without_a_public_channel(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    changes: dict[str, object],
    channel: str,
    code: int,
) -> None:
    animal = await animal_of(db_session, **changes)
    response = await panel_client.get(f"/animals/{animal.id}/contactar?canal={channel}")
    assert response.status_code == code
    assert await count(db_session, "contact_click", str(animal.id)) == 0


@pytest.mark.asyncio
async def test_searches_count_known_values_only(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    number = uuid.uuid4().int % 1_000_000 + 1_000_000
    name = f"Zzmunicipio{number}"
    db_session.add(Department(id=number, name="Zzdepto"))
    await db_session.flush()
    db_session.add(Municipality(id=number, name=name, department_id=number))
    await db_session.commit()
    key = f"{name}|felino"

    url = f"/animals/list?municipality={name.lower()}&species=Gato"
    assert (await panel_client.get(url)).status_code == 200
    assert await count(db_session, "search", key) == 1
    assert await count(db_session, "search_empty", key) == 1

    # Free text never reaches the table
    before = await count(db_session, "search", "otro|otra")
    await panel_client.get(
        "/animals/list?municipality=ana%40example.org&species=3001112233"
    )
    assert await count(db_session, "search", "otro|otra") == before + 1

    # The first load of the catalog is not a search
    before = await count(db_session, "search", "todos|todas")
    await panel_client.get("/animals/list")
    assert await count(db_session, "search", "todos|todas") == before


@pytest.mark.asyncio
async def test_registrations_and_panel_logins_are_counted(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: object
) -> None:
    registrations = await count(db_session, "source_registration")
    logins = await count(db_session, "panel_login")
    response = await panel_client.post(
        "/sources/register",
        data={
            "name": f"Huellas {next_ip()}",
            "type": "community",
            "municipality": "Bogotá",
            "department": "Cundinamarca",
            "accept_terms": "true",
            "contact_email": "nueva@example.org",
        },
        headers={"X-Forwarded-For": next_ip()},
    )
    assert response.status_code == 200
    source: Source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    assert await count(db_session, "source_registration") == registrations + 1
    assert await count(db_session, "panel_login") == logins + 1


@pytest.mark.asyncio
async def test_a_counting_failure_does_not_break_the_page(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    animal = await animal_of(db_session)
    # Longer than the column, so the database refuses the row
    monkeypatch.setattr(demand, "today", lambda: "not a date")
    response = await panel_client.get(f"/animals/{animal.id}")
    assert response.status_code == 200 and animal.name in response.text
