"""The hourly CLI job: warn, expire, finish, apply and purge."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app import cli, housekeeping
from app.config import settings
from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate, CommunityVote
from app.domains.sterilization.models import Campaign
from app.shared.models.signed_token import SignedToken
from tests.conftest import Sent, make_source, next_ip


def days(number: float) -> datetime:
    return datetime.now(UTC) + timedelta(days=number)


@pytest.fixture(autouse=True)
def admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@example.org")


async def run(
    db: AsyncSession, engine: AsyncEngine, dry_run: bool = False
) -> dict[str, Any]:
    @asynccontextmanager
    async def sessions() -> AsyncIterator[AsyncSession]:
        try:
            yield db
        except Exception:
            await db.rollback()
            raise

    return await housekeeping.run(
        datetime.now(UTC), dry_run, sessions=sessions, lock_engine=engine
    )


async def seed(db: AsyncSession) -> dict[str, Any]:
    """One record for every step, under one organization."""
    address = f"{uuid.uuid4().hex}@example.org"
    source = await make_source(db, contact_email=address)

    def animal(**changes: object) -> AnimalProfile:
        values: dict[str, object] = {
            "source_id": source.id,
            "name": f"Animal {next_ip()}",
            "species": "canino",
            "municipality": "Zzhouse",
            "foto_url": "/media/x.webp",
        }
        return AnimalProfile(**(values | changes))

    rows: dict[str, Any] = {
        "soon": animal(expires_at=days(5)),
        "later": animal(expires_at=days(20)),
        "expired": animal(expires_at=days(-1)),
        "adopted": animal(expires_at=days(-1), status="adopted"),
        "reported": animal(expires_at=days(20)),
        "ended": Campaign(
            source_id=source.id,
            title=f"Jornada {next_ip()}",
            municipality="Zzhouse",
            starts_at=days(-3),
            ends_at=days(-2),
            species=["canino"],
        ),
        "old_token": SignedToken(
            jti=uuid.uuid4(),
            purpose="panel_login",
            subject_type="source",
            subject_id=source.id,
            expires_at=days(-31),
        ),
        "fresh_token": SignedToken(
            jti=uuid.uuid4(),
            purpose="panel_login",
            subject_type="source",
            subject_id=source.id,
            expires_at=days(-2),
        ),
    }
    db.add_all(rows.values())
    await db.commit()

    def report(**changes: object) -> CommunityUpdate:
        values: dict[str, object] = {
            "animal_id": rows["reported"].id,
            "update_type": "adopted",
        }
        return CommunityUpdate(**(values | changes))

    rows["overdue"] = report(status="flagged", flagged_at=days(-3.1))
    rows["waiting"] = report(status="flagged", flagged_at=days(-2.9))
    rows["old_report"] = report(status="rejected", resolved_at=days(-31))
    db.add_all([rows["overdue"], rows["waiting"], rows["old_report"]])
    await db.flush()
    db.add(
        CommunityVote(update_id=rows["old_report"].id, voter_key="a" * 64, kind="net")
    )
    await db.commit()
    rows["source"], rows["address"] = source, address
    return rows


def sent_to(outbox: Sent, address: str) -> list[str]:
    return [text for to, _, text in outbox if to == address]


async def votes(db: AsyncSession, report: CommunityUpdate) -> int:
    query = select(func.count()).where(CommunityVote.update_id == report.id)
    return await db.scalar(query) or 0


async def token_exists(db: AsyncSession, row: SignedToken) -> bool:
    query = select(SignedToken.jti).where(SignedToken.jti == row.jti)
    return await db.scalar(query) is not None


@pytest.mark.asyncio
async def test_housekeeping_does_every_step(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    rows = await seed(db_session)
    result = await run(db_session, engine)

    assert result["failed"] == []
    for key in (
        "animals_notified",
        "animals_expired",
        "campaigns_finished",
        "reports_applied",
        "tokens_purged",
        "votes_purged",
    ):
        assert result[key] >= 1, key
    for key in ("soon", "later", "expired", "adopted", "reported", "ended"):
        await db_session.refresh(rows[key])
    for key in ("overdue", "waiting"):
        await db_session.refresh(rows[key])

    assert rows["soon"].renewal_notified_at is not None
    assert rows["soon"].status == "available"
    assert rows["later"].renewal_notified_at is None
    assert rows["expired"].status == "expired"
    assert rows["adopted"].status == "adopted"
    assert rows["ended"].status == "finished"
    assert rows["overdue"].status == "auto_applied"
    assert rows["overdue"].resolved_at is not None
    assert rows["waiting"].status == "flagged"
    assert rows["reported"].status == "adopted"
    assert not await token_exists(db_session, rows["old_token"])
    assert await token_exists(db_session, rows["fresh_token"])
    assert await votes(db_session, rows["old_report"]) == 0

    mail = sent_to(outbox, rows["address"])
    renew = [text for text in mail if "/panel/renovar/" in text]
    assert len(renew) == 1 and rows["soon"].name in renew[0]
    applied = [text for text in mail if rows["reported"].name in text]
    assert len(applied) == 1
    assert any(rows["reported"].name in t for t in sent_to(outbox, "admin@example.org"))


@pytest.mark.asyncio
async def test_second_run_sends_nothing_again(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    rows = await seed(db_session)
    await run(db_session, engine)
    first = len(sent_to(outbox, rows["address"]))
    result = await run(db_session, engine)
    assert len(sent_to(outbox, rows["address"])) == first
    assert result["animals_notified"] == 0
    assert result["reports_applied"] == 0


@pytest.mark.asyncio
async def test_dry_run_counts_without_writing(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    rows = await seed(db_session)
    result = await run(db_session, engine, dry_run=True)

    assert result["dry_run"] is True
    assert result["animals_notified"] >= 1
    assert result["animals_expired"] >= 1
    assert result["reports_applied"] >= 1
    assert result["tokens_purged"] >= 1
    assert result["votes_purged"] >= 1
    assert outbox == []
    for key in ("soon", "expired", "ended", "overdue"):
        await db_session.refresh(rows[key])
    assert rows["soon"].renewal_notified_at is None
    assert rows["expired"].status == "available"
    assert rows["ended"].status == "scheduled"
    assert rows["overdue"].status == "flagged"
    assert await token_exists(db_session, rows["old_token"])
    assert await votes(db_session, rows["old_report"]) == 1


@pytest.mark.asyncio
async def test_a_failing_step_does_not_stop_the_others(
    db_session: AsyncSession,
    engine: AsyncEngine,
    outbox: Sent,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = await seed(db_session)

    async def boom(*_: object) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(housekeeping, "expire_animals", boom)
    result = await run(db_session, engine)
    assert result["failed"] == ["animals_expired"]
    assert result["campaigns_finished"] >= 1
    assert housekeeping.exit_code(result) == 1
    await db_session.refresh(rows["ended"])
    assert rows["ended"].status == "finished"


@pytest.mark.asyncio
async def test_a_refused_notice_is_retried_next_time(
    db_session: AsyncSession,
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = await seed(db_session)
    monkeypatch.setattr(housekeeping, "send_email", lambda *_: False)
    result = await run(db_session, engine)
    assert "animals_notified" in result["failed"]
    await db_session.refresh(rows["soon"])
    assert rows["soon"].renewal_notified_at is None


@pytest.mark.asyncio
async def test_a_second_run_at_the_same_time_does_nothing(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    rows = await seed(db_session)
    async with engine.connect() as holder:
        await holder.execute(select(func.pg_advisory_lock(housekeeping.LOCK_KEY)))
        try:
            result = await run(db_session, engine)
        finally:
            await holder.execute(select(func.pg_advisory_unlock(housekeeping.LOCK_KEY)))
    assert result == {"dry_run": False, "locked": True, "failed": []}
    assert housekeeping.exit_code(result) == 0
    assert outbox == []
    await db_session.refresh(rows["expired"])
    assert rows["expired"].status == "available"


@pytest.mark.parametrize(("failed", "code"), [([], 0), (["tokens_purged"], 1)])
@pytest.mark.asyncio
async def test_cli_prints_one_json_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failed: list[str],
    code: int,
) -> None:
    seen: list[tuple[datetime, bool]] = []

    async def fake(now: datetime, dry_run: bool) -> dict[str, Any]:
        seen.append((now, dry_run))
        return {"dry_run": dry_run, "locked": False, "failed": failed}

    monkeypatch.setattr(housekeeping, "run", fake)
    argv = ["housekeeping", "--dry-run", "--now", "2027-01-02T03:04:05"]
    assert await cli.main(argv) == code
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["failed"] == failed
    assert seen == [(datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC), True)]


@pytest.mark.asyncio
async def test_a_campaign_finishes_on_the_colombian_clock(
    db_session: AsyncSession, engine: AsyncEngine, outbox: Sent
) -> None:
    rows = await seed(db_session)
    # Campaign times are what a Colombian clock showed, labelled UTC
    wall = datetime.now(timezone(timedelta(hours=-5))).replace(tzinfo=UTC)
    ended: Campaign = rows["ended"]
    ended.ends_at = wall + timedelta(hours=1)
    await db_session.commit()
    await run(db_session, engine)
    await db_session.refresh(ended)
    assert ended.status == "scheduled"

    ended.ends_at = wall - timedelta(hours=1)
    await db_session.commit()
    await run(db_session, engine)
    await db_session.refresh(ended)
    assert ended.status == "finished"
