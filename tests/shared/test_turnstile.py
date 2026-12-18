"""Server-side Turnstile verification."""

from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.shared import turnstile

Handler = Callable[[httpx.Request], httpx.Response]


def _answer(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    monkeypatch.setattr(turnstile, "transport", httpx.MockTransport(handler))


async def test_sends_token_secret_ip_and_idempotency_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, list[str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == turnstile.SITEVERIFY_URL
        seen.update(parse_qs(request.content.decode()))
        return httpx.Response(200, json={"success": True})

    _answer(monkeypatch, handler)

    assert await turnstile.verify_turnstile("tok", "203.0.113.9") is True
    assert seen["response"] == ["tok"]
    assert seen["secret"] == [settings.TURNSTILE_SECRET_KEY]
    assert seen["remoteip"] == ["203.0.113.9"]
    assert seen["idempotency_key"]


@pytest.mark.parametrize("app_env", ["development", "production"])
async def test_a_refused_token_is_rejected_everywhere(
    monkeypatch: pytest.MonkeyPatch, app_env: str
) -> None:
    monkeypatch.setattr(settings, "APP_ENV", app_env)
    _answer(monkeypatch, lambda _: httpx.Response(200, json={"success": False}))

    assert await turnstile.verify_turnstile("tok", "203.0.113.9") is False


@pytest.mark.parametrize(
    ("app_env", "allowed"), [("development", True), ("production", False)]
)
async def test_missing_token_and_network_errors_fail_closed_in_production(
    monkeypatch: pytest.MonkeyPatch, app_env: str, allowed: bool
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    monkeypatch.setattr(settings, "APP_ENV", app_env)
    _answer(monkeypatch, down)

    assert await turnstile.verify_turnstile("tok", "203.0.113.9") is allowed
    assert await turnstile.verify_turnstile(None, "203.0.113.9") is allowed


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"TURNSTILE_SITE_KEY": "0x4real", "TURNSTILE_SECRET_KEY": None},
        {
            "TURNSTILE_SITE_KEY": "1x00000000000000000000AA",
            "TURNSTILE_SECRET_KEY": "1x0000000000000000000000000000000AA",
        },
    ],
)
def test_production_refuses_the_test_keys(overrides: dict[str, str | None]) -> None:
    values: dict[str, Any] = {
        "APP_ENV": "production",
        "BASE_URL": "https://sos.example",
        "ADMIN_EMAIL": "admin@example.org",
        "R2_ENDPOINT": "https://r2.example",
        "R2_ACCESS_KEY_ID": "id",
        "R2_SECRET_ACCESS_KEY": "secret",
        "R2_BUCKET_NAME": "bucket",
        "R2_PUBLIC_URL": "https://media.example",
        "MEDIA_PUBLIC_ORIGIN": "https://media.example",
        **overrides,
    }
    with pytest.raises(ValidationError, match="TURNSTILE"):
        Settings(**values)
