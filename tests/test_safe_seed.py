"""The seed never deletes data and never loads sample data in production."""

import re
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.sources.models import Source
from app.shared.models.location import Department, Municipality
from seed import colombia_geo
from seed.__main__ import async_main
from seed.colombia_geo import load_departments, load_municipalities
from tests.conftest import make_source

ROOT = Path(__file__).resolve().parent.parent


async def _count(db: AsyncSession, model: type) -> int:
    return await db.scalar(select(func.count()).select_from(model)) or 0


async def _snapshot(db: AsyncSession) -> list[tuple[int, str, int]]:
    rows = await db.execute(
        select(Municipality.id, Municipality.name, Municipality.department_id).order_by(
            Municipality.id
        )
    )
    return [(r[0], r[1], r[2]) for r in rows]


async def _clean_catalog(db: AsyncSession) -> None:
    await db.execute(delete(Municipality))
    await db.execute(delete(Department))
    await db.flush()


async def _run_seed(db: AsyncSession) -> None:
    await load_departments(db)
    await load_municipalities(db)


@pytest.mark.asyncio
async def test_seed_twice_changes_nothing(db_session: AsyncSession) -> None:
    await _clean_catalog(db_session)
    await _run_seed(db_session)
    first = await _snapshot(db_session)
    await _run_seed(db_session)
    assert await _count(db_session, Department) == 33
    assert await _snapshot(db_session) == first
    assert len(first) == 1123


@pytest.mark.asyncio
async def test_seed_repairs_catalog_without_deleting_anything(
    db_session: AsyncSession,
) -> None:
    await _clean_catalog(db_session)
    await _run_seed(db_session)
    source = await make_source(db_session)
    before = (source.id, source.name, source.municipality)

    # one department fewer (and its municipalities), one municipality renamed and one deleted
    gone = (await db_session.scalar(select(func.max(Department.id)))) or 0
    await db_session.execute(
        delete(Municipality).where(Municipality.department_id == gone)
    )
    await db_session.execute(delete(Department).where(Department.id == gone))
    await db_session.execute(
        update(Municipality).where(Municipality.id == 5001).values(name="Renamed")
    )
    await db_session.execute(delete(Municipality).where(Municipality.id == 5002))
    await db_session.flush()
    # rows the catalog does not know about must survive: the seed never deletes
    db_session.add(Department(id=998, name="Local extra"))
    await db_session.flush()
    db_session.add(Municipality(id=99998, name="Local extra town", department_id=998))
    await db_session.flush()
    ids_before = set(await db_session.scalars(select(Municipality.id)))

    await _run_seed(db_session)

    assert await _count(db_session, Department) == 34
    assert await _count(db_session, Municipality) == 1124
    assert ids_before < set(await db_session.scalars(select(Municipality.id)))
    assert (
        await db_session.scalar(
            select(Municipality.name).where(Municipality.id == 5001)
        )
        != "Renamed"
    )
    kept = await db_session.get(Source, source.id)
    assert kept is not None
    assert (kept.id, kept.name, kept.municipality) == before
    assert await _count(db_session, Source) >= 1


def test_seed_has_no_destructive_path() -> None:
    assert not hasattr(colombia_geo, "_clear_location_data")
    assert "sa_delete" not in Path(colombia_geo.__file__).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_missing_catalog_file_fails_loudly(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await _clean_catalog(db_session)
    monkeypatch.setattr(colombia_geo, "DATA_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="departments.json"):
        await load_departments(db_session)


@pytest.mark.asyncio
async def test_demo_refuses_to_run_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from seed import __main__ as cli
    from seed import demo_fixtures

    monkeypatch.setattr(settings, "APP_ENV", "production")
    called: list[str] = []

    async def spy() -> None:
        called.append("geo")

    monkeypatch.setattr(cli, "seed_colombia_geo", spy)
    with pytest.raises(SystemExit) as exc:
        await async_main(["--demo"])
    assert exc.value.code not in (0, None)
    assert called == []
    with pytest.raises(RuntimeError, match="production"):
        await demo_fixtures.seed_demo_fixtures()


@pytest.mark.asyncio
async def test_demo_runs_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    from seed import __main__ as cli

    monkeypatch.setattr(settings, "APP_ENV", "development")
    calls: list[str] = []

    async def geo() -> None:
        calls.append("geo")

    async def demo() -> None:
        calls.append("demo")

    monkeypatch.setattr(cli, "seed_colombia_geo", geo)
    monkeypatch.setattr(cli, "seed_demo_fixtures", demo)
    await async_main(["--demo"])
    assert calls == ["geo", "demo"]


def test_migrations_do_not_insert_business_data() -> None:
    """Migrations change the schema only: sample or business rows never ship in them."""
    pattern = re.compile(
        r"bulk_insert|INSERT\s+INTO|\.insert\(\)|session\.add|op\.execute\(\s*['\"]\s*INSERT",
        re.I,
    )
    offenders = [
        path.name
        for path in (ROOT / "migrations" / "versions").glob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
