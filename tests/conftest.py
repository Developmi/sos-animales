"""Shared pytest fixtures across all domain test suites."""

import io
import itertools
import os
from collections.abc import AsyncGenerator
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings
from app.database import Base, get_db
from app.domains.sources.models import Source
from app.main import app
from app.shared import cache, email, maintenance, security
from app.shared.signed_links import Purpose, create_link


@pytest.fixture(autouse=True)
def reset_security_rate_limits() -> None:
    """Ensure in-memory rate-limit fallbacks are clean for every test."""
    security._action_fallback.clear()
    security._create_update_fallback.clear()


@pytest_asyncio.fixture
async def engine() -> AsyncGenerator[AsyncEngine, None]:
    # Use TEST_DATABASE_URL if defined, otherwise fallback to settings.DATABASE_URL
    test_db_url = os.getenv("TEST_DATABASE_URL", settings.DATABASE_URL)
    engine = create_async_engine(test_db_url, echo=False)

    # Create tables if not existing (checkfirst=True)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, checkfirst=True)
        )

    yield engine

    # Dispose of engine connection pool after tests
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """
    Creates an isolated database session for each test.
    Performs rollback at teardown to prevent test data persistence.
    """
    connection = await engine.connect()
    # Begin a global transaction for this test
    transaction = await connection.begin()

    AsyncSessionTest = async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async with AsyncSessionTest() as session:
        yield session

    # Roll back all changes made during the test execution
    if transaction.is_active:
        await transaction.rollback()
    await connection.close()


def jpeg_bytes() -> bytes:
    """A real, tiny JPEG: uploads are now validated by content."""
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "orange").save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def isolated_media_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never write test photos into the working tree."""
    monkeypatch.setattr(settings, "MEDIA_LOCAL_DIR", str(tmp_path / "media"))
    monkeypatch.setattr(settings, "R2_ENDPOINT", None)


@pytest.fixture(autouse=True)
def isolated_maintenance_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The flag file is global: parallel test runs would see each other's."""
    monkeypatch.setattr(maintenance, "SENTINEL_FILE_PATH", tmp_path / "maintenance")


@pytest.fixture(autouse=True)
def no_metrics_port(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test runs must not fight over a real port."""
    monkeypatch.setattr(settings, "METRICS_PORT", 0, raising=False)


_networks = itertools.count()


def next_ip() -> str:
    """An address on a network no other vote has used."""
    number = next(_networks)
    return f"10.{number // 256 % 256}.{number % 256}.1"


ORIGIN = {"Origin": "http://localhost:8000"}
Sent = list[tuple[str, str, str]]


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Sent:
    """Record emails as (recipient, subject, text) instead of sending them."""
    sent: Sent = []

    class Recorder:
        def send(self, to: str, subject: str, text: str, html: str) -> bool:
            sent.append((to, subject, text))
            return True

    monkeypatch.setattr(email, "get_email_provider", lambda: Recorder())
    return sent


@pytest_asyncio.fixture
async def panel_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """The app over the test transaction, with a real Valkey for the panel."""
    valkey = cache.init_valkey(settings.VALKEY_URL)
    async for key in valkey.scan_iter("panel_access:*"):
        await valkey.delete(key)

    async def override() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.pop(get_db, None)
    await cache.close_valkey()


async def make_source(db: AsyncSession, **changes: object) -> Source:
    values: dict[str, object] = {
        "name": f"Fundación {next_ip()}",
        "type": "verified_shelter",
        "status": "verified",
        "is_active": True,
        "municipality": "Bogotá",
        "department": "Cundinamarca",
        "contact_email": "huellas@example.org",
    }
    source = Source(**(values | changes))
    db.add(source)
    await db.commit()
    return source


async def sign_in(client: AsyncClient, db: AsyncSession, source: Source) -> None:
    """Follow a real access link and keep the session cookie in the client."""
    token = await create_link(
        db, Purpose.PANEL_LOGIN, "source", source.id, timedelta(minutes=15)
    )
    await db.commit()
    response = await client.post(f"/panel/entrar/{token}", headers=ORIGIN)
    assert response.status_code == 303
