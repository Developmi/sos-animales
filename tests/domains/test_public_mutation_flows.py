"""Integration test for public shelter self-registration (/sources/register)."""

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.sources.models import Source
from app.main import app


@pytest_asyncio.fixture
async def app_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """HTTP client bound to the test database session."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def sample_test_source(db_session: AsyncSession) -> Source:
    source = Source(
        name="Refugio San Roque",
        type="verified_shelter",
        municipality="Bogotá",
        department="Cundinamarca",
        contact_email="sanroque@sos-animales.org",
        contact_whatsapp="+573101234567",
        is_active=True,
        status="verified",
    )
    db_session.add(source)
    await db_session.commit()
    await db_session.refresh(source)
    return source


# ── TEST 1: Public shelter self-registration ─────────────────────────────────


@pytest.mark.asyncio
async def test_public_source_registration_success(
    app_client: AsyncClient, db_session: AsyncSession, outbox: object
) -> None:
    """A public shelter must be able to self-register without an admin session."""
    form_data = {
        "name": "Fundación Patitas Felices",
        "type": "verified_shelter",
        "department": "Antioquia",
        "municipality": "Medellín",
        "contact_email": "contacto@patitasfelices.org",
        "contact_whatsapp": "+573001234567",
        "contact_url": "https://instagram.com/patitasfelices",
        "accept_terms": "true",
    }

    response = await app_client.post(
        "/sources/register", data=form_data, follow_redirects=False
    )

    # Must be 200 OK with confirmation message, NEVER 302 to /auth/login
    assert response.status_code == 200
    assert (
        "solicitud enviada" in response.text.lower()
        or "gracias por registrar" in response.text.lower()
    )
