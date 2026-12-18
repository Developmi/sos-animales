"""B1: source visibility, closed public animal form, mandatory email and escaping."""

import re
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from markupsafe import escape
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.auth.middleware import require_auth
from app.domains.community.models import CommunityUpdate
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from app.main import app
from app.shared.geo import get_active_municipalities

XSS = "<img src=x onerror=alert(1)>"
HIDDEN = [("pending", True), ("verified", False), ("inactive", False)]


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


async def make_source(db: AsyncSession, status: str, active: bool) -> Source:
    source = Source(
        name=f"Refugio {status} {active} Zzq",
        type="community",
        municipality="Zzqville",
        department="Antioquia",
        contact_email="b1@example.org",
        status=status,
        is_active=active,
    )
    db.add(source)
    await db.commit()
    return source


async def make_children(db: AsyncSession, source: Source) -> tuple[int, int]:
    animal = AnimalProfile(
        source_id=source.id,
        name=f"Animal-{source.id}-{XSS}",
        species="canino",
        municipality="Zzqville",
        status="available",
        foto_url="/static/favicon.ico",
    )
    campaign = Campaign(
        source_id=source.id,
        title=f"Jornada-{source.id}",
        municipality="Zzqville",
        starts_at=datetime.now(UTC) + timedelta(days=3),
        species=["canino"],
        status="scheduled",
        is_free=True,
    )
    db.add_all([animal, campaign])
    await db.commit()
    return animal.id, campaign.id


@pytest.mark.parametrize("path", ["/sterilization/new", "/sources"])
@pytest.mark.parametrize(("status", "active"), HIDDEN)
async def test_non_public_source_is_not_listed(
    client: AsyncClient,
    db_session: AsyncSession,
    path: str,
    status: str,
    active: bool,
) -> None:
    source = await make_source(db_session, status, active)
    response = await client.get(path)
    assert response.status_code == 200
    assert source.name not in response.text


async def test_fixed_point_and_animal_forms_hide_pending_source(
    client: AsyncClient,
    db_session: AsyncSession,
    public_animal_form: None,
) -> None:
    source = await make_source(db_session, "pending", True)
    for path in ("/animals/new", "/sterilization/fixed-points/new"):
        response = await client.get(path)
        assert response.status_code == 200
        assert source.name not in response.text


@pytest.mark.parametrize(("status", "active"), HIDDEN)
async def test_non_public_source_and_its_records_are_hidden(
    client: AsyncClient, db_session: AsyncSession, status: str, active: bool
) -> None:
    source = await make_source(db_session, status, active)
    animal_id, campaign_id = await make_children(db_session, source)

    assert (await client.get(f"/sources/{source.id}")).status_code == 404
    assert (await client.get(f"/animals/{animal_id}")).status_code == 404
    assert (
        await client.get(f"/sterilization/campaigns/{campaign_id}")
    ).status_code == 404

    animals = await client.get("/animals/list?municipality=Zzqville")
    assert f"/animals/{animal_id}'" not in animals.text
    campaigns = await client.get("/sterilization/campaigns?municipality=Zzqville")
    assert f"Jornada-{source.id}" not in campaigns.text
    assert "Zzqville" not in await get_active_municipalities(db_session)


async def test_public_source_and_its_records_are_visible_and_escaped(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session, "verified", True)
    animal_id, campaign_id = await make_children(db_session, source)

    for path in (
        f"/sources/{source.id}",
        f"/animals/{animal_id}",
        f"/sterilization/campaigns/{campaign_id}",
    ):
        response = await client.get(path)
        assert response.status_code == 200
        assert XSS not in response.text
    listing = await client.get("/animals/list?municipality=Zzqville")
    assert str(escape(XSS)) in listing.text
    assert f"/animals/{animal_id}'" in listing.text
    assert "Zzqville" in await get_active_municipalities(db_session)


async def test_profile_does_not_put_names_inside_inline_javascript(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """HTML-escaping is undone before an inline handler runs, so quotes matter."""
    source = await make_source(db_session, "verified", True)
    animal_id, _ = await make_children(db_session, source)
    animal = await db_session.get(AnimalProfile, animal_id)
    assert animal is not None
    animal.name = "x');alert(1);//"
    await db_session.commit()

    response = await client.get(f"/animals/{animal_id}")
    assert "Foto de x\\u0027);alert(1)" in response.text
    assert "Foto de x');alert" not in response.text


async def test_public_animal_form_is_closed_by_default(client: AsyncClient) -> None:
    assert (await client.get("/animals/new")).status_code == 404
    assert (await client.post("/animals/", data={})).status_code == 404
    home = await client.get("/")
    assert 'href="/animals/new' not in home.text


@pytest.mark.parametrize("email", ["", "not-an-email", None])
async def test_source_registration_requires_valid_email(
    client: AsyncClient, email: str | None
) -> None:
    data = {
        "name": "Sin Correo Zzq",
        "type": "community",
        "municipality": "Zzqville",
        "department": "Antioquia",
        "accept_terms": "true",
    }
    if email is not None:
        data["contact_email"] = email
    response = await client.post("/sources/register", data=data)
    assert response.status_code == 400


async def test_registration_failure_does_not_leak_exception_text(
    client: AsyncClient,
) -> None:
    data = {
        "name": "Falla Zzq",
        "type": "community",
        "municipality": "Zzqville",
        "department": "Antioquia",
        "contact_email": "ok@example.org",
        "accept_terms": "true",
    }
    with patch(
        "app.domains.sources.router.register_source",
        side_effect=RuntimeError("secret-dsn"),
    ):
        response = await client.post("/sources/register", data=data)
    assert response.status_code == 400
    assert "secret-dsn" not in response.text


async def test_community_report_error_is_generic(client: AsyncClient) -> None:
    response = await client.post(
        "/community/update", data={"update_type": XSS, "animal_id": "999999999"}
    )
    assert response.status_code == 400
    assert XSS not in response.text


async def test_active_municipality_options_are_escaped(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session, "verified", True)
    animal_id, _ = await make_children(db_session, source)
    animal = await db_session.get(AnimalProfile, animal_id)
    assert animal is not None
    animal.municipality = '"><script>alert(1)</script>'
    await db_session.commit()

    response = await client.get("/sterilization/active-municipality-options")
    assert "<script>" not in response.text.lower()


async def test_key_handlers_do_not_put_names_inside_javascript_strings(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session, "verified", True)
    animal_id, _ = await make_children(db_session, source)
    animal = await db_session.get(AnimalProfile, animal_id)
    assert animal is not None
    animal.name = "x');alert(1);//"
    await db_session.commit()

    response = await client.get(f"/animals/{animal_id}")
    handlers = re.findall(r"onkeydown='([^']*)'", response.text)
    assert any("Foto de x\\u0027);alert(1)" in h for h in handlers)


@pytest.mark.parametrize(("status", "active"), HIDDEN)
async def test_hidden_records_cannot_be_reported_listed_voted_or_renewed(
    client: AsyncClient, db_session: AsyncSession, status: str, active: bool
) -> None:
    source = await make_source(db_session, status, active)
    animal_id, campaign_id = await make_children(db_session, source)
    note = CommunityUpdate(
        campaign_id=campaign_id, update_type="cancelled", note="nota-oculta", votes=1
    )
    db_session.add(note)
    await db_session.commit()

    for target in ({"campaign_id": campaign_id}, {"animal_id": animal_id}):
        response = await client.post(
            "/community/update",
            data={"update_type": "confirmed"} | {k: str(v) for k, v in target.items()},
        )
        assert response.status_code == 400
    listing = await client.get(f"/community/list?campaign_id={campaign_id}")
    assert "nota-oculta" not in listing.text
    assert (await client.post(f"/community/{note.id}/vote")).status_code == 404
    assert (
        await client.post(f"/sterilization/confirm/campaign/{campaign_id}")
    ).status_code == 404


@pytest.mark.parametrize(
    "path", ["/sterilization/new", "/sterilization/fixed-points/new"]
)
async def test_admin_cannot_publish_under_a_non_public_source(
    client: AsyncClient, db_session: AsyncSession, path: str
) -> None:
    source = await make_source(db_session, "pending", True)
    app.dependency_overrides[require_auth] = lambda: None
    response = await client.post(
        path,
        data={
            "source_id": str(source.id),
            "title": "Jornada Zzq",
            "name": "Punto Zzq",
            "municipality": "Zzqville",
            "address": "Calle 1",
            "schedule_text": "Lunes",
            "starts_at": "2027-01-10T10:00:00",
            "species": "canino",
        },
    )
    assert response.status_code == 400
    assert "verificada y activa" in response.text
