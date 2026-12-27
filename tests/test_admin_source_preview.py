"""The admin sees exactly what they are about to approve; the public never sees an unapproved organization."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.main import app
from tests.conftest import make_source


def _admin_token() -> str:
    return jwt.encode(
        {"sub": "admin", "exp": datetime.now(UTC) + timedelta(minutes=10)},
        settings.JWT_SECRET,
        algorithm="HS256",
    )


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


@pytest.mark.asyncio
async def test_the_admin_previews_a_pending_organization_with_every_field(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(
        db_session,
        status="pending",
        name="Fundación Pendiente",
        contact_email="pendiente@sos-e2e.com",
        contact_whatsapp="3001234567",
        contact_url="https://pendiente.sos-e2e.com",
        description="Rescatamos perros en la ladera",
    )
    res = await client.get(
        f"/admin/sources/{source.id}/preview", cookies={"access_token": _admin_token()}
    )
    assert res.status_code == 200
    for expected in (
        "Fundación Pendiente",
        "pendiente@sos-e2e.com",
        "3001234567",
        "https://pendiente.sos-e2e.com",
        "Rescatamos perros en la ladera",
        "Vista previa de administrador",
        "pendiente",
        "Solo visible para administradores",
    ):
        assert expected in res.text, expected
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-robots-tag"] == "noindex, nofollow"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert '<meta name="robots" content="noindex, nofollow">' in res.text


@pytest.mark.asyncio
async def test_the_preview_needs_an_admin_session(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session, status="pending")
    res = await client.get(f"/admin/sources/{source.id}/preview")
    assert res.status_code in (302, 401, 403)
    assert source.name not in res.text


@pytest.mark.asyncio
async def test_the_preview_of_an_unknown_organization_is_404(
    client: AsyncClient,
) -> None:
    res = await client.get(
        "/admin/sources/999999/preview", cookies={"access_token": _admin_token()}
    )
    assert res.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "public"),
    [
        ({"status": "pending"}, False),
        ({"status": "rejected"}, False),
        ({"status": "verified", "is_active": False}, False),
        ({"status": "verified", "is_active": True}, True),
    ],
)
async def test_the_public_profile_only_shows_verified_active_organizations(
    client: AsyncClient,
    db_session: AsyncSession,
    changes: dict[str, object],
    public: bool,
) -> None:
    source = await make_source(db_session, **changes)
    res = await client.get(f"/sources/{source.id}")
    assert res.status_code == (200 if public else 404)


@pytest.mark.asyncio
async def test_the_admin_list_links_to_the_preview_not_to_the_public_page(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session, status="pending")
    res = await client.get(
        "/admin/sources?status=pending", cookies={"access_token": _admin_token()}
    )
    assert f'href="/admin/sources/{source.id}/preview"' in res.text
    assert f'href="/sources/{source.id}"' not in res.text


@pytest.mark.asyncio
async def test_the_preview_is_not_in_robots_or_the_sitemap(
    client: AsyncClient,
) -> None:
    assert "/admin" in (await client.get("/robots.txt")).text
    assert "preview" not in (await client.get("/sitemap.xml")).text
