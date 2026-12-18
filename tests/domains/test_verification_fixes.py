"""Regressions found by the independent review of the launch blocks."""

import asyncio
import csv
import io
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app import housekeeping
from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.community.models import CommunityUpdate
from app.domains.panel import animals as panel_animals
from app.domains.panel.models import PanelAudit
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from app.main import app
from app.shared import email, media
from app.shared.models.signed_token import SignedToken
from tests.conftest import (
    ORIGIN,
    Sent,
    jpeg_bytes,
    make_source,
    next_ip,
    sign_in,
)


@pytest.mark.parametrize("action", ["create", "rename"])
@pytest.mark.asyncio
async def test_simultaneous_posts_cannot_repeat_an_animal_name(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    # Real sessions and commits: one shared test transaction cannot race
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override() -> AsyncIterator[AsyncSession]:
        async with sessions() as session:
            yield session

    store = media.store_images

    async def slow_store(images: list[media.ProcessedImage]) -> list[tuple[str, str]]:
        await asyncio.sleep(0.2)
        return await store(images)

    check = panel_animals._require_free_name

    async def slow_check(*args: object) -> None:
        await check(*args)  # type: ignore[arg-type]
        await asyncio.sleep(0.2)

    monkeypatch.setattr("app.domains.panel.animals.store_images", slow_store)
    monkeypatch.setattr(panel_animals, "_require_free_name", slow_check)
    async with sessions() as db:
        source = await make_source(db)
        animals = [
            AnimalProfile(
                source_id=source.id,
                name=f"Antes {n}",
                species="canino",
                municipality="Bogotá",
                foto_url="/media/a.webp",
            )
            for n in range(2 if action == "rename" else 0)
        ]
        db.add_all(animals)
        await db.commit()
    app.dependency_overrides[get_db] = override
    fields = {"name": "Gemelo", "species": "canino", "municipality": "Bogotá"}
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            async with sessions() as db:
                await sign_in(client, db, source)
            if action == "create":
                photo = ("fotos", ("a.jpg", jpeg_bytes(), "image/jpeg"))
                posts = [
                    client.post(
                        "/panel/animales", data=fields, files=[photo], headers=ORIGIN
                    )
                    for _ in range(2)
                ]
            else:
                posts = [
                    client.post(f"/panel/animales/{a.id}", data=fields, headers=ORIGIN)
                    for a in animals
                ]
            answers = await asyncio.gather(*posts)
        assert sorted(a.status_code for a in answers) == [303, 400]
        async with sessions() as db:
            named = await db.scalar(
                select(func.count()).where(
                    AnimalProfile.source_id == source.id,
                    AnimalProfile.name == "Gemelo",
                )
            )
        assert named == 1
        if action == "create":
            assert len(list(Path(settings.MEDIA_LOCAL_DIR).iterdir())) == 2
    finally:
        app.dependency_overrides.pop(get_db, None)
        async with sessions() as db:
            for model in (AnimalProfile, PanelAudit):
                await db.execute(delete(model).where(model.source_id == source.id))
            await db.execute(
                delete(SignedToken).where(
                    SignedToken.subject_type == "source",
                    SignedToken.subject_id == source.id,
                )
            )
            await db.execute(delete(Source).where(Source.id == source.id))
            await db.commit()


TOKEN_PAGES = [
    "/panel/entrar/a.1.b",
    "/panel/renovar/a.1.b",
    "/reportes/a.1.b",
    "/sources/confirm/a.1.b",
]


@pytest.mark.parametrize("path", TOKEN_PAGES)
@pytest.mark.asyncio
async def test_pages_with_a_token_in_the_url_load_nothing_third_party(
    panel_client: AsyncClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    monkeypatch.setattr(settings, "PLAUSIBLE_DOMAIN", "example.org")
    monkeypatch.setattr(settings, "PLAUSIBLE_URL", "https://stats.example/s.js")
    page = (await panel_client.get(path)).text
    assert "<main" in page
    assert "plausible" not in page.lower()
    assert "challenges.cloudflare.com" not in page
    assert not re.search(
        r'<(script|img|link|iframe)[^>]+(src|href)="https?://(?!test)', page
    )
    # Other pages keep them
    other = (await panel_client.get("/panel/acceso")).text
    assert "stats.example" in other and "challenges.cloudflare.com" in other


async def overdue_report(
    db: AsyncSession, address: str, **target: object
) -> CommunityUpdate:
    source = await make_source(db, contact_email=address)
    values: dict[str, object] = {
        "source_id": source.id,
        "name": f"Animal {next_ip()}",
        "species": "canino",
        "municipality": "Zzfix",
        "foto_url": "/media/a.webp",
    }
    update_type = str(target.pop("update_type", "adopted"))
    animal = AnimalProfile(**(values | target))
    db.add(animal)
    await db.flush()
    report = CommunityUpdate(
        animal_id=animal.id,
        update_type=update_type,
        status="flagged",
        flagged_at=datetime.now(UTC) - timedelta(days=4),
    )
    db.add(report)
    await db.commit()
    return report


async def apply_overdue(db: AsyncSession) -> int:
    return await housekeeping.apply_overdue_reports(db, datetime.now(UTC), False)


@pytest.mark.parametrize(
    "target",
    [
        {"status": "inactive"},
        {"status": "expired"},
        {"expires_at": datetime.now(UTC) - timedelta(days=1)},
        {"update_type": "wrong_info"},
        {"status": "adopted"},
    ],
)
@pytest.mark.asyncio
async def test_no_notice_when_an_overdue_report_changes_nothing(
    db_session: AsyncSession, outbox: Sent, target: dict[str, object]
) -> None:
    report = await overdue_report(db_session, "quieta@example.org", **dict(target))
    await apply_overdue(db_session)
    await db_session.refresh(report)
    assert report.status == "auto_applied"
    assert [to for to, _, _ in outbox if to == "quieta@example.org"] == []


@pytest.mark.asyncio
async def test_a_notice_that_raises_does_not_skip_the_others(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await overdue_report(db_session, "primera@example.org")
    await overdue_report(db_session, "segunda@example.org")
    tried: list[str] = []

    def explode(to: str, *_: object) -> bool:
        tried.append(to)
        raise RuntimeError("provider broke")

    monkeypatch.setattr(housekeeping, "send_email", explode)
    with pytest.raises(housekeeping.EmailNotSent):
        await apply_overdue(db_session)
    assert {"primera@example.org", "segunda@example.org"} <= set(tried)


async def register(client: AsyncClient, name: str) -> "object":
    return await client.post(
        "/sources/register",
        data={
            "name": name,
            "type": "community",
            "municipality": "Bogotá",
            "department": "Cundinamarca",
            "accept_terms": "true",
            "contact_email": "victima@example.org",
        },
        headers={"X-Forwarded-For": next_ip()},
    )


@pytest.mark.asyncio
async def test_confirmation_email_carries_no_typed_text(
    panel_client: AsyncClient, outbox: Sent
) -> None:
    name = f"Gana dinero en https://malo.example {next_ip()}"
    await register(panel_client, name)
    (to, subject, text) = outbox[-1]
    assert to == "victima@example.org"
    assert "malo.example" not in subject + text
    templates = Path("app/shared/templates/email")
    for suffix in ("txt", "html"):
        assert "name" not in (templates / f"source_confirm.{suffix}").read_text()


@pytest.mark.parametrize("failure", ["refused", "raises"])
@pytest.mark.asyncio
async def test_a_failed_confirmation_email_can_be_retried_at_once(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    delivered = False

    class Provider:
        def send(self, *_: str) -> bool:
            if not delivered and failure == "raises":
                raise RuntimeError("provider broke")
            return delivered

    monkeypatch.setattr(email, "get_email_provider", lambda: Provider())
    name = f"Huellas {next_ip()}"
    first = await register(panel_client, name)
    assert first.status_code == 503  # type: ignore[attr-defined]
    assert "correo" in first.text  # type: ignore[attr-defined]
    delivered = True
    second = await register(panel_client, name)
    assert second.status_code == 200  # type: ignore[attr-defined]
    rows = await db_session.scalar(select(func.count()).where(Source.name == name))
    assert rows == 1


@pytest.mark.parametrize(
    "typed", ["+57 300 123 4567", "300-123-4567", "(300) 123 4567"]
)
@pytest.mark.asyncio
async def test_whatsapp_links_are_normalized(
    panel_client: AsyncClient, db_session: AsyncSession, typed: str
) -> None:
    town = f"Zzwa{next_ip()}"
    source = await make_source(db_session, contact_whatsapp=typed, municipality=town)
    for path in (f"/sources?municipality={town}", f"/sources/{source.id}"):
        page = (await panel_client.get(path)).text
        assert re.findall(r"wa\.me/([^?\"]*)\?", page) == ["573001234567"], path


@pytest.mark.parametrize(
    ("typed", "public"),
    [
        ("Luna, llamar al 300 123 4567", "Luna, llamar al [teléfono oculto]"),
        ("Luna +57 (300) 123-4567", "Luna [teléfono oculto]"),
        ("Cel3001234567 Luna", "Cel[teléfono oculto] Luna"),
        ("Luna fijo 601 234 5678", "Luna fijo [teléfono oculto]"),
        ("Luna 234-5678", "Luna [teléfono oculto]"),
        ("Escribe a ana.p+1@correo.com.co ya", "Escribe a [correo oculto] ya"),
        ("Calle 50 # 10-20", "Calle 50 # 10-20"),
        ("Carrera 7 No. 32-16 apto 501", "Carrera 7 No. 32-16 apto 501"),
        ("Calle 127 15-36", "Calle 127 15-36"),
        ("Cra 100 # 11-60, Torre 2", "Cra 100 # 11-60, Torre 2"),
        ("Jornada 2026-12-18", "Jornada 2026-12-18"),
    ],
)
@pytest.mark.asyncio
async def test_csv_text_hides_emails_and_phones_but_keeps_addresses(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    typed: str,
    public: str,
) -> None:
    source = await make_source(db_session, name=f"{typed} x")
    animal = AnimalProfile(
        source_id=source.id,
        name=typed,
        breed=typed,
        species="canino",
        municipality="Zzcsv",
        foto_url="/media/a.webp",
    )
    campaign = Campaign(
        source_id=source.id,
        title=typed,
        address=typed,
        municipality="Zzcsv",
        starts_at=datetime.now(UTC) + timedelta(days=9),
        species=["canino"],
    )
    db_session.add_all([animal, campaign])
    await db_session.commit()

    async def row(name: str, key: int) -> dict[str, str]:
        text = (await panel_client.get(f"/datos/{name}.csv")).text
        return next(r for r in csv.DictReader(io.StringIO(text)) if r["id"] == str(key))

    pet = await row("animales", animal.id)
    assert (pet["nombre"], pet["raza"]) == (public, public)
    event = await row("campanas", campaign.id)
    assert (event["titulo"], event["direccion"]) == (public, public)
    assert (await row("fundaciones", source.id))["nombre"] == f"{public} x"
