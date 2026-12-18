"""Shared pytest fixtures across all domain test suites."""

import os
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings
from app.database import Base
from app.shared import security


@pytest.fixture(autouse=True)
def reset_security_rate_limits() -> None:
    """Ensure in-memory rate-limit fallbacks are clean for every test."""
    security._action_fallback.clear()
    security._vote_fallback.clear()
    security._create_update_fallback.clear()
    security._pin_attempts.clear()
    security._pin_global_attempts.clear()


@pytest.fixture
def public_animal_form(monkeypatch: pytest.MonkeyPatch) -> None:
    """Open the public animal form, which is closed by default."""
    monkeypatch.setattr(settings, "PUBLIC_ANIMAL_FORM", True, raising=False)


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
