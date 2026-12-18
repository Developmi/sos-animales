"""The 4-digit PIN and the anonymous publishing form are gone."""

import re
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import Base
from app.domains.animals.models import AnimalProfile
from tests.conftest import Sent, make_source

PIN_WORD = re.compile(r"\bPIN\b", re.IGNORECASE)


def test_no_table_keeps_a_pin() -> None:
    for table in Base.metadata.tables.values():
        assert "pin_hash" not in table.columns, table.name


@pytest.mark.asyncio
async def test_public_publishing_and_pin_routes_are_gone(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    animal = AnimalProfile(
        source_id=source.id,
        name="Lupe",
        species="canino",
        foto_url="/media/l.webp",
        municipality="Bogotá",
    )
    db_session.add(animal)
    await db_session.commit()

    form = await panel_client.get(f"/animals/new?source_id={source.id}")
    assert form.status_code == 303
    assert form.headers["location"] == "/panel/acceso"
    assert (await panel_client.post("/animals/", data={})).status_code == 405
    for action in ("adopt", "deactivate"):
        response = await panel_client.post(
            f"/animals/{animal.id}/{action}", data={"pin": "1234"}
        )
        assert response.status_code == 404
    await db_session.refresh(animal)
    assert animal.status == "available"

    for path in (
        "/",
        "/animals/",
        f"/animals/{animal.id}",
        "/animals/list",
        "/sources/register",
        f"/sources/{source.id}",
        "/legal/privacy",
        "/legal/data-processing",
        "/legal/terms",
        "/legal/cookies",
    ):
        page = await panel_client.get(path)
        assert page.status_code == 200, path
        assert not PIN_WORD.search(page.text), path
        assert 'href="/animals/new' not in page.text, path
    assert 'href="/panel/acceso"' in (await panel_client.get("/")).text


@pytest.mark.asyncio
async def test_admin_campaign_sends_no_pin(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.domains.sterilization.tools.geocode_address",
        AsyncMock(return_value=(None, None)),
    )
    source = await make_source(db_session)
    token = jwt.encode({"sub": "admin"}, settings.JWT_SECRET, algorithm="HS256")
    panel_client.cookies.set("access_token", token)
    response = await panel_client.post(
        "/sterilization/new",
        data={
            "source_id": str(source.id),
            "title": "Jornada del admin",
            "municipality": "Bogotá",
            "address": "Calle 50 # 10-20",
            "starts_at": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
            "species": ["canino"],
        },
    )
    assert response.status_code == 200
    assert "Jornada del admin" in response.text
    assert not PIN_WORD.search(response.text)
    assert outbox == []
