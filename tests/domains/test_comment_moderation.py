"""Visitor comments are published only after the administrator approves them."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.community.detect import find_personal_data, highlight, kinds
from app.domains.community.models import CommunityUpdate
from app.domains.community.tools import (
    decide_comment,
    discard_report,
    register_update,
)
from app.main import app
from tests.conftest import ORIGIN, make_source

TEXT = "Escriban a ana@example.org o llamen al 300 123 4567 <script>x</script>"


def _admin() -> dict[str, str]:
    token = jwt.encode(
        {"sub": "admin", "exp": datetime.now(UTC) + timedelta(minutes=10)},
        settings.JWT_SECRET,
        algorithm="HS256",
    )
    return {"access_token": token}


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


async def _report(db: AsyncSession, note: str | None = TEXT) -> CommunityUpdate:
    source = await make_source(db)
    animal = AnimalProfile(
        name="Michi",
        species="felino",
        municipality="Bogotá",
        source_id=source.id,
        foto_url="https://example.com/a.jpg",
        status="available",
    )
    db.add(animal)
    await db.commit()
    return await register_update(
        db, "wrong_info", "198.51.100.20", note=note, animal_id=animal.id
    )


async def _public(client: AsyncClient, report: CommunityUpdate) -> str:
    return (await client.get(f"/community/list?animal_id={report.animal_id}")).text


def test_it_finds_colombian_phones_emails_links_and_ids() -> None:
    text = "3001234567, +57 310 555 1234, 601 234 5678, a@b.co, https://x.co/a, www.y.com, CC 1.020.304.050, cédula 79123456"
    assert kinds(text) == ["correo", "documento", "enlace", "teléfono"]
    assert len(find_personal_data(text)) == 8


def test_plain_text_has_no_findings_and_highlight_escapes() -> None:
    assert find_personal_data("La gata tiene 3 años y 2 cachorros.") == []
    html = str(highlight("<b>hola</b> 3001234567"))
    assert "&lt;b&gt;hola&lt;/b&gt;" in html and "<mark" in html


@pytest.mark.asyncio
async def test_a_new_comment_waits_and_a_blank_one_does_not(
    db_session: AsyncSession,
) -> None:
    assert (await _report(db_session)).note_status == "pending"
    assert (await _report(db_session, "   ")).note_status == "none"
    assert (await _report(db_session, None)).note_status == "none"


@pytest.mark.asyncio
async def test_the_queue_needs_an_admin_and_the_post_needs_the_origin(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    report = await _report(db_session)
    assert (
        await client.get("/admin/comentarios", follow_redirects=False)
    ).status_code in (302, 401)
    assert (
        await client.post(f"/admin/comentarios/{report.id}/aprobar", cookies=_admin())
    ).status_code == 403
    assert (
        await client.post(f"/admin/comentarios/{report.id}/aprobar", headers=ORIGIN)
    ).status_code in (302, 401)
    await db_session.refresh(report)
    assert report.note_status == "pending"


@pytest.mark.asyncio
async def test_the_queue_shows_the_text_with_warnings_escaped(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _report(db_session)
    html = (await client.get("/admin/comentarios", cookies=_admin())).text
    assert "Atención: el texto parece incluir" in html
    assert "<mark" in html and "&lt;script&gt;" in html and "<script>x" not in html
    assert "Descartar reporte" in html


@pytest.mark.asyncio
async def test_approving_publishes_the_text_with_its_date_and_is_idempotent(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    report = await _report(db_session, "El gato ya fue adoptado por una familia")
    assert "adoptado por una familia" not in await _public(client, report)
    res = await client.post(
        f"/admin/comentarios/{report.id}/aprobar", cookies=_admin(), headers=ORIGIN
    )
    assert res.status_code == 303
    html = await _public(client, report)
    assert "adoptado por una familia" in html
    assert "Comentario en revisión" not in html
    await db_session.refresh(report)
    first = report.note_reviewed_at
    assert first is not None
    again = await client.post(
        f"/admin/comentarios/{report.id}/rechazar", cookies=_admin(), headers=ORIGIN
    )
    assert again.status_code == 303
    await db_session.refresh(report)
    assert report.note_status == "approved" and report.note_reviewed_at == first


@pytest.mark.asyncio
async def test_rejecting_never_shows_the_text_and_says_so_without_repeating_it(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    report = await _report(db_session)
    await client.post(
        f"/admin/comentarios/{report.id}/rechazar",
        data={"reason": "datos personales"},
        cookies=_admin(),
        headers=ORIGIN,
    )
    html = await _public(client, report)
    assert "no se publicó" in html
    assert "300 123 4567" not in html and "ana@example.org" not in html
    await db_session.refresh(report)
    assert report.review_reason == "datos personales"


@pytest.mark.asyncio
async def test_discarding_a_report_hides_even_an_approved_comment(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    report = await _report(db_session, "Comentario aprobado")
    assert await decide_comment(db_session, report.id, approve=True)
    assert "Comentario aprobado" in await _public(client, report)
    assert await discard_report(db_session, report.id, "spam")
    html = await _public(client, report)
    assert "Comentario aprobado" not in html
    assert "Reporte descartado" in html
    assert not await discard_report(db_session, report.id, "again")


@pytest.mark.asyncio
async def test_unapproved_text_is_nowhere_else(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    report = await _report(db_session, "Texto secreto sin aprobar")
    for path in (
        f"/community/list?animal_id={report.animal_id}",
        f"/animals/{report.animal_id}",
        "/sitemap.xml",
        "/datos",
        "/animals/",
    ):
        assert "Texto secreto sin aprobar" not in (await client.get(path)).text, path
