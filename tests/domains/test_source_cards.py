"""The directory shows each organization's logo and its own description."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import make_source


@pytest.mark.asyncio
async def test_a_card_shows_the_logo_and_the_real_description(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    source.logo_url = "https://media.example.org/logos/1.webp"
    source.description = "Rescatamos <b>gatos</b> en el barrio."
    await db_session.flush()
    html = (await panel_client.get("/sources/")).text
    assert 'src="https://media.example.org/logos/1.webp"' in html
    assert f'alt="Logo de {source.name}"' in html
    assert "Rescatamos &lt;b&gt;gatos&lt;/b&gt; en el barrio." in html
    assert "Canales de adopción abiertos" not in html


@pytest.mark.asyncio
async def test_without_logo_or_description_the_card_still_makes_sense(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    source.logo_url = None
    source.description = None
    await db_session.flush()
    html = (await panel_client.get("/sources/")).text
    assert "aún no ha escrito su presentación" in html
    assert 'alt="Logo de' not in html
