"""The organization sees the reports about its records at once, and the text only once approved."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.community.tools import decide_comment, discard_report, register_update
from tests.conftest import make_source, sign_in


async def _animal(db: AsyncSession, source_id: int, name: str) -> AnimalProfile:
    animal = AnimalProfile(
        name=name,
        species="felino",
        municipality="Bogotá",
        source_id=source_id,
        foto_url="https://example.com/a.jpg",
        status="available",
    )
    db.add(animal)
    await db.commit()
    return animal


@pytest.mark.asyncio
async def test_the_panel_lists_reports_with_the_comment_pending(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    animal = await _animal(db_session, source.id, "Michi")
    report = await register_update(
        db_session,
        "wrong_info",
        "198.51.100.40",
        note="Dato privado 3001112233",
        animal_id=animal.id,
    )
    await sign_in(panel_client, db_session, source)
    html = (await panel_client.get("/panel")).text
    assert "Reportes de la comunidad" in html
    assert "Michi" in html and "datos erróneos" in html
    assert "Comentario pendiente de revisión" in html
    assert "3001112233" not in html
    await decide_comment(db_session, report.id, approve=True)
    assert "Dato privado 3001112233" in (await panel_client.get("/panel")).text
    await discard_report(db_session, report.id, "spam")
    after = (await panel_client.get("/panel")).text
    assert "Dato privado 3001112233" not in after and "Descartado" in after


@pytest.mark.asyncio
async def test_an_organization_never_sees_another_ones_reports(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    mine = await make_source(db_session)
    other = await make_source(db_session)
    theirs = await _animal(db_session, other.id, "Ajeno")
    await register_update(
        db_session, "wrong_info", "198.51.100.41", animal_id=theirs.id
    )
    await sign_in(panel_client, db_session, mine)
    html = (await panel_client.get("/panel")).text
    assert "Ajeno" not in html
    assert "Aún no hay reportes" in html
