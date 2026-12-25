"""Tests for legal routes, custom error handlers, and template wiring."""

from collections.abc import AsyncGenerator, Iterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.main import app


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac


@pytest.mark.asyncio
async def test_legal_cookies_returns_200(client: AsyncClient) -> None:
    response = await client.get("/legal/cookies")
    assert response.status_code == 200
    assert "Cookies" in response.text


@pytest.mark.asyncio
async def test_legal_terms_returns_200(client: AsyncClient) -> None:
    response = await client.get("/legal/terms")
    assert response.status_code == 200
    assert "Términos" in response.text


@pytest.mark.asyncio
async def test_legal_data_processing_returns_200(client: AsyncClient) -> None:
    response = await client.get("/legal/data-processing")
    assert response.status_code == 200
    text = response.text
    assert "datos personales" in text.lower()
    assert "Miguel Ángel Lozano Aguilar" in text
    assert "miguel@sosanimales.app" in text
    assert "31 de diciembre de 2026" in text


@pytest.mark.asyncio
async def test_404_handler_renders_custom_page(client: AsyncClient) -> None:
    response = await client.get("/nonexistent-route-xyz-12345")
    assert response.status_code == 404
    assert "Página no encontrada" in response.text


@pytest.mark.asyncio
async def test_home_includes_footer(client: AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert "/legal/privacy" in response.text
    # Verify cookie consent banner is included with links to policies and Plausible blocker script
    assert "cookie-consent" in response.text
    assert "/legal/cookies" in response.text
    assert "/legal/data-processing" in response.text
    assert "plausible-tracker-script" in response.text


@pytest.mark.asyncio
async def test_plausible_meta_rendered_when_configured(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "PLAUSIBLE_DOMAIN", "sos-animales.test")
    monkeypatch.setattr(settings, "PLAUSIBLE_URL", "https://plausible.test/script.js")

    response = await client.get("/")
    assert response.status_code == 200
    assert '<meta name="plausible-domain" content="sos-animales.test"' in response.text
    assert (
        '<meta name="plausible-url" content="https://plausible.test/script.js"'
        in response.text
    )


@pytest.mark.asyncio
async def test_campaign_form_smoke(client: AsyncClient) -> None:
    # ponytail: smoke test — campaign_form requires DB, search page is DB-free.
    response = await client.get("/sterilization/search")
    assert response.status_code == 200


@pytest.fixture
def invalid_route() -> Iterator[str]:
    """A route that fails inside its body, as a schema check would."""

    class Payload(BaseModel):
        count: int

    async def fail() -> None:
        Payload.model_validate({"count": "x"})

    app.add_api_route("/test-invalid", fail)
    yield "/test-invalid"
    app.router.routes.pop()


@pytest.mark.asyncio
async def test_validation_error_handler_returns_422_html(
    client: AsyncClient, invalid_route: str
) -> None:
    response = await client.get(invalid_route, headers={"accept": "text/html"})
    assert response.status_code == 422
    assert "Datos inválidos" in response.text


@pytest.mark.asyncio
async def test_validation_error_handler_returns_422_json(
    client: AsyncClient, invalid_route: str
) -> None:
    response = await client.get(invalid_route, headers={"accept": "application/json"})
    assert response.status_code == 422
    assert "detail" in response.json()


async def _privacy(client: AsyncClient) -> str:
    response = await client.get("/legal/privacy")
    assert response.status_code == 200
    return " ".join(response.text.split())


@pytest.mark.asyncio
async def test_privacy_policy_names_processors_and_the_voter_digest(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(settings, "PLAUSIBLE_DOMAIN", "sos-animales.test")
    monkeypatch.setattr(settings, "PLAUSIBLE_URL", "https://plausible.test/script.js")
    text = await _privacy(client)
    for processor in (
        "Cloudflare Turnstile",
        "Cloudflare R2",
        "Resend",
        "Plausible Analytics",
        "OpenStreetMap",
    ):
        assert processor in text
    assert "Unsplash" not in text
    assert "resumen criptográfico con clave" in text
    assert "/24" in text and "/64" in text
    for fact in (
        "sos_voter_token",
        "sos_panel",
        "access_token",
        "cookie-consent",
        "Ley 1581 de 2012",
        "Superintendencia de Industria y Comercio",
        "GPS",
        "Miguel Ángel Lozano Aguilar",
        "miguel@sosanimales.app",
        "security@sosanimales.app",
        "Oracle Cloud Infrastructure",
        "90 días",
        "31 de diciembre de 2026",
        "1.4.1",
    ):
        assert fact in text
    assert "SOS Animales Colombia" in text
    assert "!" not in text.split("<h1", 1)[1].split("</main>")[0].replace("<!--", "")


@pytest.mark.asyncio
async def test_privacy_policy_only_names_the_services_in_use(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(settings, "PLAUSIBLE_DOMAIN", None)
    text = await _privacy(client)
    assert "SMTP" in text
    assert "Resend" not in text
    assert "Plausible Analytics" not in text


@pytest.mark.parametrize("path", ["/legal/cookies", "/legal/data-processing"])
@pytest.mark.asyncio
async def test_legal_pages_list_every_cookie_the_app_sets(
    client: AsyncClient, path: str
) -> None:
    text = (await client.get(path)).text
    for name in ("sos_voter_token", "sos_panel", "access_token", "cookie-consent"):
        assert name in text
    assert "Turnstile" in text


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.asyncio
async def test_analytics_is_only_announced_when_configured(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, configured: bool
) -> None:
    from app.config import settings

    monkeypatch.setattr(
        settings, "PLAUSIBLE_DOMAIN", "sos.test" if configured else None
    )
    monkeypatch.setattr(
        settings, "PLAUSIBLE_URL", "https://p.test/s.js" if configured else None
    )
    cookies = (await client.get("/legal/cookies")).text
    assert ("Plausible Analytics:" in cookies) is configured
    home = (await client.get("/")).text
    assert ("estadísticas de visitas" in home) is configured


@pytest.mark.asyncio
async def test_all_legal_texts_share_one_version_and_date(
    client: AsyncClient,
) -> None:
    from app.shared.legal import LEGAL_VERSION, effective_date_es

    for path in (
        "/legal/privacy",
        "/legal/terms",
        "/legal/cookies",
        "/legal/data-processing",
    ):
        text = (await client.get(path)).text
        assert f"Versión {LEGAL_VERSION}" in text, path
        assert effective_date_es() in text, path
        assert "1.4.0" not in text and "25 de diciembre" not in text, path
        assert "julio de 2026" not in text, path


@pytest.mark.asyncio
async def test_minimum_age_is_stated_in_terms_policy_and_form(
    client: AsyncClient,
) -> None:
    assert "mayor de 18 años" in (await client.get("/legal/terms")).text
    assert "mayores de 18 años" in (await client.get("/legal/privacy")).text
    assert "mayor de 18 años" in (await client.get("/sources/register")).text
