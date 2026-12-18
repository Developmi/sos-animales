import time
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio

from app.shared.security import generate_pin, hash_pin, verify_pin

# ponytail: unique prefix per test run avoids stale Valkey key collisions
_UNIQUE = str(int(time.time() * 1000))[-6:]


def test_generate_pin() -> None:
    pin = generate_pin()
    assert len(pin) == 4
    assert pin.isdigit()


def test_hash_and_verify_pin() -> None:
    pin = "1234"
    hashed = hash_pin(pin)

    assert hashed != pin
    assert verify_pin(pin, hashed) is True
    assert verify_pin("9999", hashed) is False


# --- Valkey lifecycle fixture for rate limiting tests ---


@pytest_asyncio.fixture(autouse=True)
async def _init_valkey_for_tests() -> AsyncGenerator[None, None]:
    """Ensure valkey_client is initialized before async rate limit tests,
    and torn down after each test."""
    from app.config import settings
    from app.shared.geo import close_valkey, init_valkey

    init_valkey(settings.VALKEY_URL)
    yield
    await close_valkey()


# --- Valkey-based async rate limiting tests (M1-01) ---


@pytest.mark.asyncio
async def test_vote_timestamps_dict_removed() -> None:
    """_vote_timestamps should no longer exist in security module."""
    import app.shared.security as sec

    assert not hasattr(sec, "_vote_timestamps"), (
        "_vote_timestamps dict must be removed — rate limiting uses Valkey now"
    )
