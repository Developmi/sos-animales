"""Registration, email confirmation, admin review and the public profile."""

import io
import re
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.sources.models import Source
from app.shared.signed_links import Purpose, create_link
from tests.conftest import ORIGIN, Sent, make_source, next_ip, sign_in


@pytest.fixture(autouse=True)
def admin_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@example.org")


@pytest.fixture
async def admin(panel_client: AsyncClient) -> AsyncGenerator[AsyncClient, None]:
    claims = {"sub": "admin", "exp": datetime.now(UTC) + timedelta(hours=1)}
    panel_client.cookies.set(
        "access_token", jwt.encode(claims, settings.JWT_SECRET, algorithm="HS256")
    )
    panel_client.headers["Origin"] = "http://localhost:8000"
    yield panel_client


async def register(client: AsyncClient, name: str, email: str) -> None:
    response = await client.post(
        "/sources/register",
        data={
            "name": name,
            "type": "community",
            "municipality": "Bogotá",
            "department": "Cundinamarca",
            "accept_terms": "true",
            "contact_email": email,
        },
        headers={"X-Forwarded-For": next_ip()},
    )
    assert response.status_code == 200
    assert "correo" in response.text


async def by_name(db: AsyncSession, name: str) -> Source:
    query = select(Source).where(Source.name == name)
    source = (await db.execute(query)).scalar_one()
    await db.refresh(source)
    return source


def confirmation_link(outbox: Sent, address: str) -> str:
    text = [text for to, _, text in outbox if to == address][-1]
    match = re.search(r"http://localhost:8000(/sources/confirm/\S+)", text)
    assert match
    return match.group(1)


def admin_notices(outbox: Sent) -> list[str]:
    return [text for to, _, text in outbox if to == "admin@example.org"]


@pytest.mark.asyncio
async def test_registration_waits_for_the_email_to_be_confirmed(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    name = f"Huellas {next_ip()}"
    await register(panel_client, name, "nueva@example.org")
    source = await by_name(db_session, name)
    assert source.status == "unconfirmed"
    assert admin_notices(outbox) == []
    assert (await panel_client.get(f"/sources/{source.id}")).status_code == 404
    assert name not in (await panel_client.get("/sources")).text
    link = confirmation_link(outbox, "nueva@example.org")

    shown = await panel_client.get(link)
    assert shown.status_code == 200 and name in shown.text
    assert shown.headers["cache-control"] == "no-store"
    assert (await by_name(db_session, name)).status == "unconfirmed"

    assert (await panel_client.post(link)).status_code == 200
    assert (await by_name(db_session, name)).status == "pending"
    assert len(admin_notices(outbox)) == 1
    assert "/admin/sources?status=pending" in admin_notices(outbox)[0]
    assert (await panel_client.post(link)).status_code == 410
    assert (await panel_client.get(link)).status_code == 410
    assert len(admin_notices(outbox)) == 1


@pytest.mark.parametrize(
    ("status", "ttl"),
    [("unconfirmed", timedelta(seconds=-1)), ("rejected", timedelta(hours=1))],
)
@pytest.mark.asyncio
async def test_expired_or_outdated_confirmation_does_nothing(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    status: str,
    ttl: timedelta,
) -> None:
    source = await make_source(db_session, status=status)
    token = await create_link(
        db_session, Purpose.SOURCE_EMAIL_CONFIRM, "source", source.id, ttl
    )
    await db_session.commit()
    assert (await panel_client.post(f"/sources/confirm/{token}")).status_code == 410
    await db_session.refresh(source)
    assert source.status == status


@pytest.mark.asyncio
async def test_an_abandoned_registration_can_be_done_again(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    name = f"Huellas {next_ip()}"
    abandoned = await make_source(
        db_session,
        name=name,
        status="unconfirmed",
        created_at=datetime.now(UTC) - timedelta(hours=49),
        contact_email="typo@example.org",
    )
    await register(panel_client, name, "bien@example.org")
    source = await by_name(db_session, name)
    assert source.id == abandoned.id
    assert source.contact_email == "bien@example.org"
    assert confirmation_link(outbox, "bien@example.org")


@pytest.mark.asyncio
async def test_admin_sees_pending_organizations_oldest_first(
    admin: AsyncClient, db_session: AsyncSession
) -> None:
    now = datetime.now(UTC)
    newer = await make_source(db_session, status="pending", created_at=now)
    older = await make_source(
        db_session,
        status="pending",
        created_at=now - timedelta(days=3),
        contact_email="vieja@example.org",
        contact_whatsapp="3001112233",
    )
    unconfirmed = await make_source(db_session, status="unconfirmed")

    page = (await admin.get("/admin/sources?status=pending")).text
    assert page.index(older.name) < page.index(newer.name)
    assert unconfirmed.name not in page
    assert "vieja@example.org" in page and "3001112233" in page
    assert f"/admin/sources/{older.id}/verify" in page
    assert f"/admin/sources/{older.id}/reject" in page


@pytest.mark.asyncio
async def test_verifying_publishes_and_tells_how_to_get_in(
    admin: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    source = await make_source(db_session, status="pending")
    response = await admin.post(f"/admin/sources/{source.id}/verify")
    assert response.status_code == 200
    assert (await admin.get(f"/sources/{source.id}")).status_code == 200
    assert [to for to, _, _ in outbox] == ["huellas@example.org"]
    assert "http://localhost:8000/panel/acceso" in outbox[0][2]

    await admin.post(f"/admin/sources/{source.id}/verify")
    assert len(outbox) == 1


@pytest.mark.asyncio
async def test_rejecting_sends_the_reason(
    admin: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    source = await make_source(db_session, status="pending")
    url = f"/admin/sources/{source.id}/reject"
    assert (await admin.post(url, data={"reason": "  "})).status_code == 400
    assert outbox == []

    response = await admin.post(url, data={"reason": "No pudimos confirmar datos"})
    assert response.status_code == 303
    await db_session.refresh(source)
    assert source.status == "rejected"
    assert [to for to, _, _ in outbox] == ["huellas@example.org"]
    assert "No pudimos confirmar datos" in outbox[0][2]
    # Only pending organizations can be rejected
    assert (await admin.post(url, data={"reason": "otra"})).status_code == 409


@pytest.mark.asyncio
async def test_rejecting_needs_the_admin(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session, status="pending")
    response = await panel_client.post(
        f"/admin/sources/{source.id}/reject",
        data={"reason": "x"},
        headers={"Origin": "http://localhost:8000"},
    )
    assert response.status_code == 302
    await db_session.refresh(source)
    assert source.status == "pending"


def png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "teal").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_organization_edits_its_profile(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    name = source.name
    before = await panel_client.get(f"/sources/{source.id}")
    assert (
        "shelter-hero-logo" in before.text
        and "<img" not in before.text.split("shelter-hero-logo")[1].split("</div>")[0]
    )
    form = await panel_client.get("/panel/perfil")
    assert 'name="description"' in form.text and 'name="logo"' in form.text

    response = await panel_client.post(
        "/panel/perfil",
        data={
            "description": "Rescatamos <b>perros</b>",
            "contact_whatsapp": "+57 300 111 2233",
            "name": "Otro nombre",
            "municipality": "Cali",
        },
        files={"logo": ("logo.png", png(900, 600), "image/png")},
        headers=ORIGIN,
    )
    assert response.status_code == 303
    await db_session.refresh(source)
    assert (source.name, source.municipality) == (name, "Bogotá")
    assert source.contact_whatsapp == "+57 300 111 2233"
    assert source.logo_url
    stored = Path(settings.MEDIA_LOCAL_DIR) / source.logo_url.rsplit("/", 1)[1]
    with Image.open(stored) as logo:
        assert (logo.format, logo.size) == ("WEBP", (512, 512))

    profile = (await panel_client.get(f"/sources/{source.id}")).text
    assert "Rescatamos &lt;b&gt;perros&lt;/b&gt;" in profile
    assert f'src="{source.logo_url}"' in profile

    # A later edit without a new file keeps the logo
    logo_url = source.logo_url
    await panel_client.post("/panel/perfil", data={}, headers=ORIGIN)
    await db_session.refresh(source)
    assert source.logo_url == logo_url and source.description is None


@pytest.mark.parametrize(
    ("data", "files"),
    [
        ({"description": "a" * 1001}, None),
        ({"contact_whatsapp": "javascript:alert(1)"}, None),
        ({}, {"logo": ("x.png", b"<html>", "image/png")}),
    ],
)
@pytest.mark.asyncio
async def test_invalid_profile_changes_nothing(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    data: dict[str, str],
    files: dict[str, tuple[str, bytes, str]] | None,
) -> None:
    source = await make_source(db_session, description="Antes")
    await sign_in(panel_client, db_session, source)
    response = await panel_client.post(
        "/panel/perfil", data=data, files=files, headers=ORIGIN
    )
    assert response.status_code == 400
    await db_session.refresh(source)
    assert (source.description, source.logo_url) == ("Antes", None)
