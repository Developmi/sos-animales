"""Link previews and the public open data files."""

import csv
import io
import re
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.animals.models import AnimalProfile
from app.domains.sources.models import Source
from app.domains.sterilization.models import Campaign
from tests.conftest import make_source, next_ip

NAMES = ("animales", "campanas", "fundaciones")


def meta(page: str, key: str) -> str:
    match = re.search(rf'<meta (?:property|name)="{key}" content="([^"]*)"', page)
    assert match, key
    return match.group(1)


async def records(
    db: AsyncSession, **source_changes: object
) -> tuple[Source, AnimalProfile, Campaign]:
    source = await make_source(
        db,
        contact_email="secreto@example.org",
        contact_whatsapp="3009998877",
        **source_changes,
    )
    animal = AnimalProfile(
        source_id=source.id,
        name=f"Animal {next_ip()}",
        species="canino",
        municipality="Zzdata",
        foto_url="/media/a.webp",
        foto_thumb_url="/media/a_thumb.webp",
        description="Escribe a otro@example.org",
    )
    campaign = Campaign(
        source_id=source.id,
        title=f"Jornada {next_ip()}",
        municipality="Zzdata",
        starts_at=datetime.now(UTC) + timedelta(days=9),
        species=["canino"],
    )
    db.add_all([animal, campaign])
    await db.commit()
    return source, animal, campaign


@pytest.mark.asyncio
async def test_record_pages_have_absolute_link_previews(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source, animal, campaign = await records(
        db_session, logo_url="https://media.example.org/logo.webp"
    )
    base = "http://localhost:8000"
    page = (await panel_client.get(f"/animals/{animal.id}")).text
    assert meta(page, "og:image") == f"{base}/media/a_thumb.webp"
    assert meta(page, "og:url") == f"{base}/animals/{animal.id}"
    assert animal.name in meta(page, "og:title")
    assert meta(page, "og:description")
    assert meta(page, "og:type") == "website"
    assert meta(page, "twitter:card") == "summary_large_image"

    page = (await panel_client.get(f"/sources/{source.id}")).text
    assert meta(page, "og:image") == "https://media.example.org/logo.webp"
    assert meta(page, "og:url") == f"{base}/sources/{source.id}"

    page = (await panel_client.get(f"/sterilization/campaigns/{campaign.id}")).text
    assert meta(page, "og:url") == f"{base}/sterilization/campaigns/{campaign.id}"
    assert campaign.title in meta(page, "og:title")

    home = (await panel_client.get("/")).text
    assert meta(home, "og:url") == f"{base}/"
    assert meta(home, "og:title")


async def rows(client: AsyncClient, name: str) -> list[dict[str, str]]:
    response = await client.get(f"/datos/{name}.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "public, max-age=3600"
    return list(csv.DictReader(io.StringIO(response.text)))


@pytest.mark.asyncio
async def test_csv_has_public_records_without_contact_data(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source, animal, campaign = await records(db_session)
    base = "http://localhost:8000"
    for name, title, url in (
        ("animales", animal.name, f"{base}/animals/{animal.id}"),
        ("campanas", campaign.title, f"{base}/sterilization/campaigns/{campaign.id}"),
        ("fundaciones", source.name, f"{base}/sources/{source.id}"),
    ):
        data = await rows(panel_client, name)
        assert [r["url"] for r in data if title in r.values()] == [url]
        assert not {"correo", "email", "telefono", "whatsapp"} & set(data[0])
        text = (await panel_client.get(f"/datos/{name}.csv")).text
        for private in ("secreto@example.org", "3009998877", "otro@example.org"):
            assert private not in text


@pytest.mark.parametrize(
    "changes", [{"status": "pending"}, {"status": "rejected"}, {"is_active": False}]
)
@pytest.mark.asyncio
async def test_non_public_organizations_are_not_exported(
    panel_client: AsyncClient, db_session: AsyncSession, changes: dict[str, object]
) -> None:
    source, animal, campaign = await records(db_session, **changes)
    for name, title in zip(NAMES, (animal.name, campaign.title, source.name)):
        assert title not in (await panel_client.get(f"/datos/{name}.csv")).text


@pytest.mark.asyncio
async def test_expired_animals_and_stale_campaigns_are_not_exported(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, animal, campaign = await records(db_session)
    animal.expires_at = datetime.now(UTC) - timedelta(days=1)
    campaign.created_at = datetime.now(UTC) - timedelta(days=40)
    await db_session.commit()
    assert animal.name not in (await panel_client.get("/datos/animales.csv")).text
    assert campaign.title not in (await panel_client.get("/datos/campanas.csv")).text


@pytest.mark.asyncio
async def test_cells_cannot_become_spreadsheet_formulas(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, animal, _ = await records(db_session)
    animal.name = f"=HYPERLINK({next_ip()})"
    await db_session.commit()
    names = [r["nombre"] for r in await rows(panel_client, "animales")]
    assert f"'{animal.name}" in names


@pytest.mark.asyncio
async def test_data_page_states_the_license(panel_client: AsyncClient) -> None:
    page = (await panel_client.get("/datos")).text
    assert "CC BY 4.0" in page
    assert "creativecommons.org/licenses/by/4.0" in page
    for name in NAMES:
        assert f"/datos/{name}.csv" in page
    assert (await panel_client.get("/datos/correos.csv")).status_code == 404
    assert (await panel_client.get("/datos/animales.json")).status_code == 404
    assert 'href="/datos"' in (await panel_client.get("/")).text
