"""robots.txt and sitemap.xml are built from BASE_URL and list only what is public."""

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.main import app
from tests.conftest import make_source

ORIGIN = "https://seo.sos-e2e.com"


@pytest_asyncio.fixture
async def client(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncClient, None]:
    monkeypatch.setattr(settings, "BASE_URL", ORIGIN + "/")

    async def override() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_robots_allows_the_public_site_and_hides_private_areas(
    client: AsyncClient,
) -> None:
    res = await client.get("/robots.txt")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    lines = res.text.splitlines()
    assert "User-agent: *" in lines
    for private in ("/panel", "/admin", "/auth", "/api"):
        assert f"Disallow: {private}" in lines
    assert "Disallow: /" not in lines
    assert f"Sitemap: {ORIGIN}/sitemap.xml" in lines


@pytest.mark.asyncio
async def test_sitemap_lists_static_pages_and_only_public_animals(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    base = {"source_id": source.id, "species": "canino", "municipality": "Zzhouse"}
    listed = AnimalProfile(name="Visible", foto_url="/media/x.webp", **base)
    adopted = AnimalProfile(
        name="Adoptado", foto_url="/media/x.webp", status="adopted", **base
    )
    db_session.add_all([listed, adopted])
    await db_session.flush()

    res = await client.get("/sitemap.xml")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/xml")
    assert "max-age" in res.headers["cache-control"]
    body = res.text
    for path in ("/", "/acerca", "/animals/", "/legal/privacy", "/legal/terms"):
        assert f"<loc>{ORIGIN}{path}</loc>" in body
    assert f"<loc>{ORIGIN}/animals/{listed.id}</loc>" in body
    assert f"/animals/{adopted.id}<" not in body
    assert "//animals" not in body.replace("https://", "")
