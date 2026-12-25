"""The home page shows the real next campaign, and publishing goes through the panel."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.sterilization.models import Campaign
from app.shared.clock import campaign_now
from tests.conftest import make_source


def campaign(source_id: int, title: str, days: int, **changes: object) -> Campaign:
    values: dict[str, object] = {
        "source_id": source_id,
        "title": title,
        "municipality": "Bogotá",
        "starts_at": campaign_now() + timedelta(days=days),
        "species": ["canino"],
        "status": "scheduled",
        "last_confirmed_at": datetime.now(UTC),
    }
    return Campaign(**(values | changes))


@pytest.mark.asyncio
async def test_home_without_campaigns_shows_a_neutral_state(
    panel_client: AsyncClient,
) -> None:
    text = (await panel_client.get("/")).text
    assert "promo-cal-day" not in text
    assert "OCT" not in text
    assert "Todavía no hay jornadas publicadas" in text
    assert "/sterilization/search" in text


@pytest.mark.asyncio
async def test_home_shows_the_nearest_upcoming_published_campaign(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    db_session.add_all(
        [
            campaign(source.id, "Jornada lejana", 40),
            campaign(source.id, "Jornada cercana", 9, municipality="Cali"),
            campaign(source.id, "Jornada pasada", -3),
            campaign(source.id, "Jornada cancelada", 2, status="cancelled"),
        ]
    )
    await db_session.commit()
    text = (await panel_client.get("/")).text
    assert "Jornada cercana" in text
    assert "Cali" in text
    assert "Jornada lejana" not in text
    assert "Jornada pasada" not in text
    assert "Jornada cancelada" not in text
    day = (campaign_now() + timedelta(days=9)).day
    assert re.search(rf'promo-cal-day">{day:02d}<', text)


@pytest.mark.asyncio
async def test_home_ignores_campaigns_of_organizations_not_public(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    hidden = await make_source(db_session, status="pending")
    db_session.add(campaign(hidden.id, "Jornada oculta", 3))
    await db_session.commit()
    text = (await panel_client.get("/")).text
    assert "Jornada oculta" not in text
    assert "Todavía no hay jornadas publicadas" in text


@pytest.mark.asyncio
async def test_home_month_is_spelled_in_spanish(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    db_session.add(campaign(source.id, "Jornada en enero", 5))
    await db_session.commit()
    text = (await panel_client.get("/")).text
    month = re.search(r'promo-cal-month">([A-Z]{3})<', text)
    assert month is not None
    assert month.group(1) in {
        "ENE",
        "FEB",
        "MAR",
        "ABR",
        "MAY",
        "JUN",
        "JUL",
        "AGO",
        "SEP",
        "OCT",
        "NOV",
        "DIC",
    }


@pytest.mark.asyncio
async def test_home_still_loads_when_the_database_fails(
    panel_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: object, **kwargs: object) -> list[Campaign]:
        raise RuntimeError("database down")

    monkeypatch.setattr("app.main.find_nearby_campaigns", broken)
    response = await panel_client.get("/")
    assert response.status_code == 200
    assert "Todavía no hay jornadas publicadas" in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/", "/sterilization/search", "/sources/"])
async def test_public_pages_send_campaign_publishing_to_the_panel(
    panel_client: AsyncClient, path: str
) -> None:
    text = (await panel_client.get(path)).text
    assert 'href="/sterilization/new"' not in text
    assert 'href="/panel/acceso"' in text


@pytest.mark.asyncio
async def test_empty_search_results_send_publishing_to_the_panel(
    panel_client: AsyncClient,
) -> None:
    text = (
        await panel_client.get("/sterilization/campaigns?municipality=Inexistente")
    ).text
    assert 'href="/sterilization/new"' not in text
    assert 'href="/panel/acceso"' in text


@pytest.mark.asyncio
async def test_admin_form_route_keeps_working_for_the_admin_only(
    panel_client: AsyncClient,
) -> None:
    # Permissions do not change: posting still needs the admin session.
    response = await panel_client.post(
        "/sterilization/new",
        data={"title": "x"},
        headers={"Origin": "http://localhost:8000"},
    )
    assert response.status_code in {301, 302, 303, 401, 403}
