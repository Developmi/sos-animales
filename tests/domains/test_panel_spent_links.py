"""A spent or expired panel link never leaks whose it is, and never reuses a session by surprise."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.shared.signed_links import Purpose, consume_link, create_link
from tests.conftest import ORIGIN, make_source, sign_in


async def _spent_login_link(db: AsyncSession, source_id: int) -> str:
    token = await create_link(
        db, Purpose.PANEL_LOGIN, "source", source_id, timedelta(minutes=15)
    )
    await consume_link(db, token, Purpose.PANEL_LOGIN)
    await db.flush()
    return f"/panel/entrar/{token}"


@pytest.mark.asyncio
async def test_without_a_session_the_page_offers_a_new_link_not_the_panel(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    path = await _spent_login_link(db_session, source.id)
    res = await panel_client.get(path)
    assert res.status_code == 410
    assert "Pedir un enlace nuevo" in res.text
    assert 'href="/panel/acceso"' in res.text
    assert "Ir al panel" not in res.text


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_the_same_organization_goes_straight_to_the_panel(
    panel_client: AsyncClient, db_session: AsyncSession, method: str
) -> None:
    source = await make_source(db_session)
    path = await _spent_login_link(db_session, source.id)
    await sign_in(panel_client, db_session, source)
    res = await panel_client.request(method, path, headers=ORIGIN)
    assert res.status_code == 303
    assert res.headers["location"].startswith("/panel?aviso=")
    page = await panel_client.get(res.headers["location"])
    assert page.status_code == 200
    assert "Ya habías entrado" in page.text


@pytest.mark.asyncio
async def test_another_organizations_session_is_not_reused_silently(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    mine = await make_source(db_session, name="Fundación Propia")
    other = await make_source(db_session, name="Fundación Ajena")
    path = await _spent_login_link(db_session, other.id)
    await sign_in(panel_client, db_session, mine)
    res = await panel_client.get(path)
    assert res.status_code == 410
    assert "otra sesión" in res.text
    assert 'action="/panel/salir"' in res.text
    assert "Fundación Ajena" not in res.text and "Fundación Propia" not in res.text


@pytest.mark.asyncio
async def test_a_forged_link_assumes_nothing_even_with_a_session(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    res = await panel_client.get("/panel/entrar/not-a-real-token")
    assert res.status_code == 410
    assert "Pedir un enlace nuevo" in res.text


@pytest.mark.asyncio
async def test_a_spent_renewal_link_of_my_own_animal_goes_to_the_panel(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.domains.animals.models import AnimalProfile

    source = await make_source(db_session)
    animal = AnimalProfile(
        source_id=source.id,
        name="Canelo",
        species="canino",
        municipality="Zzhouse",
        foto_url="/media/x.webp",
    )
    db_session.add(animal)
    await db_session.flush()
    token = await create_link(
        db_session, Purpose.ANIMAL_RENEW, "animal", animal.id, timedelta(days=7)
    )
    await consume_link(db_session, token, Purpose.ANIMAL_RENEW)
    await db_session.flush()
    await sign_in(panel_client, db_session, source)
    res = await panel_client.get(f"/panel/renovar/{token}")
    assert res.status_code == 303
    assert res.headers["location"].startswith("/panel?aviso=")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/panel"),
        ("GET", "/panel/perfil"),
        ("GET", "/panel/animales/nuevo"),
        ("GET", "/panel/animales/1"),
        ("GET", "/panel/jornadas/nueva"),
        ("GET", "/panel/jornadas/1"),
        ("POST", "/panel/animales"),
        ("POST", "/panel/animales/1"),
        ("POST", "/panel/animales/1/fotos"),
        ("POST", "/panel/animales/1/retirar"),
        ("POST", "/panel/jornadas"),
        ("POST", "/panel/jornadas/1/cancelar"),
        ("POST", "/panel/perfil"),
    ],
)
async def test_no_panel_route_opens_without_a_session(
    panel_client: AsyncClient, method: str, path: str
) -> None:
    res = await panel_client.request(method, path, headers=ORIGIN)
    assert res.status_code in (303, 401, 403)
    if res.status_code == 303:
        assert res.headers["location"] == "/panel/acceso"
