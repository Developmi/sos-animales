"""A visitor's free text is never published or mailed; it waits in the database for review."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.community.schemas import NOTE_MAX
from app.domains.community.tools import register_update
from tests.conftest import make_source


async def make_animal(db: AsyncSession, source: object) -> AnimalProfile:
    animal = AnimalProfile(
        name="Michi",
        species="felino",
        municipality="Bogotá",
        source_id=source.id,  # type: ignore[attr-defined]
        foto_url="https://example.com/a.jpg",
        status="available",
    )
    db.add(animal)
    await db.commit()
    return animal


SECRET = "Llamen al 3001234567, la fundación maltrata animales"


@pytest.mark.asyncio
async def test_the_list_shows_the_reason_and_a_pending_label_but_not_the_text(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    animal = await make_animal(db_session, await make_source(db_session))
    await register_update(
        db_session, "wrong_info", "198.51.100.7", note=SECRET, animal_id=animal.id
    )
    res = await panel_client.get(f"/community/list?animal_id={animal.id}")
    assert "Datos Erróneos" in res.text
    assert "Comentario en revisión" in res.text
    assert "3001234567" not in res.text
    assert "maltrata" not in res.text


@pytest.mark.asyncio
async def test_the_text_stays_in_the_database(db_session: AsyncSession) -> None:
    animal = await make_animal(db_session, await make_source(db_session))
    report = await register_update(
        db_session, "wrong_info", "198.51.100.8", note=SECRET, animal_id=animal.id
    )
    stored = await db_session.get(CommunityUpdate, report.id)
    assert stored is not None and stored.note == SECRET


@pytest.mark.asyncio
async def test_a_note_over_the_limit_is_refused(db_session: AsyncSession) -> None:
    animal = await make_animal(db_session, await make_source(db_session))
    with pytest.raises(ValueError):
        await register_update(
            db_session,
            "wrong_info",
            "198.51.100.9",
            note="x" * (NOTE_MAX + 1),
            animal_id=animal.id,
        )


@pytest.mark.asyncio
async def test_the_form_prints_the_limit_and_the_review_notice(
    panel_client: AsyncClient,
) -> None:
    res = await panel_client.get("/community/update?animal_id=1")
    assert f'maxlength="{NOTE_MAX}"' in res.text
    assert "después de que la administración lo revise" in res.text


@pytest.mark.asyncio
async def test_the_review_page_never_shows_the_text(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    from datetime import timedelta

    from app.shared.signed_links import Purpose, create_link

    animal = await make_animal(db_session, await make_source(db_session))
    report = await register_update(
        db_session, "wrong_info", "198.51.100.10", note=SECRET, animal_id=animal.id
    )
    report.status = "flagged"
    token = await create_link(
        db_session,
        Purpose.REPORT_REVIEW,
        "community_update",
        report.id,
        timedelta(hours=72),
    )
    await db_session.commit()
    res = await panel_client.get(f"/reportes/{token}")
    assert res.status_code == 200
    assert "datos erróneos" in res.text
    assert "3001234567" not in res.text
    assert "solo cuando la administración lo revise" in res.text
