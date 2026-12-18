"""Process metrics live on their own port, never on the public one."""

import socket
from collections.abc import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from prometheus_client import REGISTRY

from app.config import settings
from app.main import app, lifespan
from app.shared import turnstile
from app.shared.email import send_email
from tests.conftest import Sent


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


def value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.mark.asyncio
async def test_metrics_are_not_on_the_public_port(client: AsyncClient) -> None:
    assert (await client.get("/metrics")).status_code == 404


@pytest.mark.asyncio
async def test_requests_are_counted_by_route_template(client: AsyncClient) -> None:
    ok = {"method": "GET", "route": "/health/live", "status": "200"}
    missing = {"method": "GET", "route": "unmatched", "status": "404"}
    before = value("sos_http_requests_total", **ok)
    lost = value("sos_http_requests_total", **missing)
    timed = value("sos_http_request_seconds_count", route="/health/live")

    await client.get("/health/live")
    await client.get("/no/such/page/12345")

    assert value("sos_http_requests_total", **ok) == before + 1
    assert value("sos_http_requests_total", **missing) == lost + 1
    assert value("sos_http_request_seconds_count", route="/health/live") == timed + 1


@pytest.mark.asyncio
async def test_route_labels_keep_the_prefix_and_hide_ids(client: AsyncClient) -> None:
    labels = {"method": "GET", "route": "/panel/entrar/{token}", "status": "410"}
    before = value("sos_http_requests_total", **labels)
    await client.get("/panel/entrar/abc.1.def")
    assert value("sos_http_requests_total", **labels) == before + 1


@pytest.mark.parametrize(("delivered", "result"), [(True, "sent"), (False, "failed")])
def test_emails_are_counted(
    monkeypatch: pytest.MonkeyPatch, delivered: bool, result: str
) -> None:
    class Provider:
        def send(self, *_: str) -> bool:
            return delivered

    monkeypatch.setattr("app.shared.email.get_email_provider", lambda: Provider())
    before = value("sos_emails_total", result=result)
    assert send_email("a@example.org", "x", "source_pending", {}) is delivered
    assert value("sos_emails_total", result=result) == before + 1


@pytest.mark.asyncio
async def test_refused_challenges_are_counted(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, outbox: Sent
) -> None:
    monkeypatch.setattr(
        turnstile,
        "transport",
        httpx.MockTransport(lambda _: httpx.Response(200, json={"success": False})),
    )
    before = value("sos_turnstile_rejected_total")
    response = await client.post(
        "/panel/acceso",
        data={"email": "a@example.org", "cf-turnstile-response": "bad"},
        headers={"Origin": "http://localhost:8000"},
    )
    assert response.status_code == 403
    assert value("sos_turnstile_rejected_total") == before + 1


@pytest.mark.asyncio
async def test_lifespan_serves_metrics_on_their_own_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    monkeypatch.setattr(settings, "METRICS_PORT", port)
    async with lifespan(app):
        async with AsyncClient() as http:
            response = await http.get(f"http://127.0.0.1:{port}/metrics")
    assert "sos_http_requests_total" in response.text
    with pytest.raises(httpx.ConnectError):
        async with AsyncClient() as http:
            await http.get(f"http://127.0.0.1:{port}/metrics")
