"""One vote per network and per browser, for as long as the report exists."""

from collections.abc import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate, CommunityVote
from app.domains.community.tools import DuplicateVoteError, cast_vote, register_update
from app.domains.sources.models import Source
from app.main import app
from app.shared import turnstile
from app.shared.ip_privacy import network_group


@pytest_asyncio.fixture
async def report(db_session: AsyncSession) -> CommunityUpdate:
    source = Source(
        name="Fundación Votos",
        type="foundation",
        municipality="Bogotá",
        department="Cundinamarca",
        contact_email="votos@example.org",
        status="verified",
        is_active=True,
    )
    db_session.add(source)
    await db_session.flush()
    animal = AnimalProfile(
        source_id=source.id,
        name="Lupe",
        species="canino",
        foto_url="/media/l.webp",
        municipality="Bogotá",
        status="available",
    )
    db_session.add(animal)
    await db_session.commit()
    return await register_update(
        db_session, "wrong_info", "198.51.100.1", animal_id=animal.id
    )


@pytest.mark.parametrize(
    ("ip", "group"),
    [
        ("203.0.113.77", "203.0.113.0/24"),
        ("2001:db8:a:b:1:2:3:4", "2001:db8:a:b::/64"),
        ("::ffff:203.0.113.77", "203.0.113.0/24"),
    ],
)
def test_network_group(ip: str, group: str) -> None:
    assert network_group(ip) == group


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("203.0.113.5", "203.0.113.200"),
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9"),
    ],
)
async def test_one_vote_per_network(
    db_session: AsyncSession, report: CommunityUpdate, first: str, second: str
) -> None:
    update_id = report.id
    voted = await cast_vote(db_session, update_id, first)
    assert voted is not None and voted.votes == 2

    with pytest.raises(DuplicateVoteError):
        await cast_vote(db_session, update_id, second)


async def test_two_networks_are_two_votes(
    db_session: AsyncSession, report: CommunityUpdate
) -> None:
    update_id = report.id
    await cast_vote(db_session, update_id, "203.0.113.5")
    voted = await cast_vote(db_session, update_id, "203.0.114.5")

    assert voted is not None and voted.votes == 3


async def test_the_creator_cannot_vote_their_own_report(
    db_session: AsyncSession, report: CommunityUpdate
) -> None:
    with pytest.raises(DuplicateVoteError):
        await cast_vote(db_session, report.id, "198.51.100.99")


async def test_the_voter_cookie_counts_across_networks(
    db_session: AsyncSession, report: CommunityUpdate
) -> None:
    update_id = report.id
    await cast_vote(db_session, update_id, "203.0.113.5", "browser-1")

    with pytest.raises(DuplicateVoteError):
        await cast_vote(db_session, update_id, "192.0.2.5", "browser-1")

    # The rejected attempt left nothing behind for its network
    voted = await cast_vote(db_session, update_id, "192.0.2.5", "browser-2")
    assert voted is not None and voted.votes == 3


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


async def test_the_same_network_is_refused_long_after_the_old_window(
    client: AsyncClient,
    report: CommunityUpdate,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = f"/community/{report.id}/vote"
    first = await client.post(url, headers={"x-forwarded-for": "203.0.113.5"})
    client.cookies.clear()
    later = 3600.0 + __import__("time").time()
    monkeypatch.setattr("time.time", lambda: later)
    second = await client.post(url, headers={"x-forwarded-for": "203.0.113.6"})

    assert "Voto registrado" in first.text
    assert "Ya registraste" in second.text


@pytest.mark.parametrize("path", ["vote", "report", "register", "confirm"])
async def test_public_posts_require_the_challenge_in_production(
    client: AsyncClient,
    report: CommunityUpdate,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(
        turnstile,
        "transport",
        httpx.MockTransport(lambda _: httpx.Response(200, json={"success": False})),
    )
    url = {
        "vote": f"/community/{report.id}/vote",
        "report": "/community/update",
        "register": "/sources/register",
        "confirm": "/sterilization/confirm/campaign/1",
    }[path]

    missing = await client.post(url, data={"update_type": "full", "name": "x"})
    refused = await client.post(url, data={"cf-turnstile-response": "bad"})

    assert missing.status_code == 403
    assert refused.status_code == 403


async def test_changing_network_does_not_give_a_browser_a_second_vote(
    client: AsyncClient, report: CommunityUpdate
) -> None:
    url = f"/community/{report.id}/vote"
    first = await client.post(url, headers={"x-forwarded-for": "203.0.113.41"})
    assert "sos_voter_token" in client.cookies
    second = await client.post(url, headers={"x-forwarded-for": "192.0.2.42"})

    assert "Voto registrado" in first.text
    assert "Ya registraste" in second.text


async def test_stored_voter_keys_do_not_contain_the_address(
    db_session: AsyncSession, report: CommunityUpdate
) -> None:
    await cast_vote(db_session, report.id, "203.0.113.77", "browser-9")

    keys = (await db_session.execute(select(CommunityVote.voter_key))).scalars().all()
    assert keys
    assert not any("203.0.113" in key or "browser-9" in key for key in keys)
