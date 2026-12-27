"""A refused form submitted through HTMX must show its message, not fail silently.

HTMX 2 swaps only 2xx responses, and `htmx:responseError` fires after that decision, so the message of a
refused Turnstile token, an expired link or a rate limit never reached the visitor.
"""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app

BASE_TEMPLATE = (
    Path(__file__).resolve().parent.parent / "app/shared/templates/base.html"
)
EVIL = {"origin": "https://evil.example"}


async def _refused(extra: dict[str, str]) -> "tuple[int, str, dict[str, str]]":
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post(
            "/panel/acceso", data={"email": "a@sos-e2e.com"}, headers=EVIL | extra
        )
    return res.status_code, res.text, dict(res.headers)


@pytest.mark.asyncio
async def test_htmx_form_error_is_a_fragment_placed_inside_the_form() -> None:
    status, body, headers = await _refused({"hx-request": "true"})
    assert status == 403
    assert body.startswith("<div") and "<html" not in body
    assert headers["hx-retarget"] == "closest form"
    assert headers["hx-reswap"] == "afterbegin"


@pytest.mark.asyncio
async def test_plain_requests_keep_their_json_answer() -> None:
    status, body, headers = await _refused({})
    assert status == 403
    assert body.startswith("{") and "hx-retarget" not in headers


def test_base_template_lets_htmx_swap_error_responses() -> None:
    html = BASE_TEMPLATE.read_text(encoding="utf-8")
    assert "htmx:beforeSwap" in html
    assert "htmx:responseError" not in html
    assert "doctype|html" in html  # whole documents are never swapped in


@pytest.mark.asyncio
async def test_registration_refusals_reach_the_form_as_fragments() -> None:
    """Terms not accepted: the message is the one the visitor must read, inside the form they filled."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post(
            "/sources/register",
            data={
                "name": "x",
                "type": "community",
                "municipality": "Medellín",
                "department": "Antioquia",
                "contact_email": "a@sos-e2e.com",
                "accept_terms": "false",
            },
            headers={"hx-request": "true"},
        )
    assert res.status_code == 400
    assert "Ley 1581" in res.text and "<html" not in res.text.lower()
