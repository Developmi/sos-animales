"""Secret tokens in a URL path never reach a log line; ordinary routes still do."""

import logging

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app

SECRET = "tok-SECRET-0123456789abcdef"
TOKEN_ROUTES = [
    ("GET", f"/panel/entrar/{SECRET}"),
    ("POST", f"/panel/entrar/{SECRET}"),
    ("GET", f"/panel/renovar/{SECRET}"),
    ("POST", f"/panel/renovar/{SECRET}"),
    ("GET", f"/sources/confirm/{SECRET}"),
    ("POST", f"/sources/confirm/{SECRET}"),
    ("GET", f"/reportes/{SECRET}"),
    ("POST", f"/reportes/{SECRET}/confirmar"),
    ("POST", f"/reportes/{SECRET}/rechazar"),
]


def _access_line(method: str, path: str) -> logging.LogRecord:
    """The record uvicorn's access logger emits for a request."""
    return logging.getLogRecordFactory()(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("10.0.0.1:5000", method, path, "1.1", 200),
        None,
    )


@pytest.mark.parametrize(("method", "path"), TOKEN_ROUTES)
def test_the_access_log_never_contains_the_token(method: str, path: str) -> None:
    record = _access_line(method, path)
    line = record.getMessage()
    assert SECRET not in line
    assert "[redacted]" in line
    assert method in line and "200" in line


def test_other_routes_are_logged_untouched() -> None:
    record = _access_line("GET", "/animals/12?species=canino")
    assert "/animals/12?species=canino" in record.getMessage()
    assert "[redacted]" not in record.getMessage()


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "path"), TOKEN_ROUTES)
async def test_no_application_log_contains_the_token(
    method: str, path: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"origin": "http://test"},
    ) as client:
        await client.request(method, path)
    # httpx here is the test client's own request log, not the server's
    for record in (r for r in caplog.records if r.name != "httpx"):
        assert SECRET not in record.getMessage(), record.name
