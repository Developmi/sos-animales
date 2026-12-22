"""Every state change under /admin must come from our own pages."""

import re

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.main import app
from tests.conftest import ORIGIN

ADMIN_POSTS = sorted(
    re.sub(r"\{[^}]+\}", "1", path)
    for path, methods in app.openapi()["paths"].items()
    if path.startswith("/admin/") and "post" in methods
)


def test_there_are_admin_posts_to_check() -> None:
    assert len(ADMIN_POSTS) >= 10


@pytest.mark.parametrize("path", ADMIN_POSTS)
@pytest.mark.parametrize(
    "headers", [{}, {"Origin": "http://evil.example"}, {"Origin": "null"}]
)
@pytest.mark.asyncio
async def test_admin_post_refuses_a_foreign_or_missing_origin(
    path: str, headers: dict[str, str]
) -> None:
    token = jwt.encode({"sub": "admin"}, settings.JWT_SECRET, algorithm="HS256")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"access_token": token},
    ) as client:
        response = await client.post(path, headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_login_still_works_without_an_origin_header() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # /auth is not under /admin: logging in and out needs no Origin header
        out = await client.post("/auth/logout", follow_redirects=False)
        assert out.status_code == 302
        assert (await client.get("/admin/", follow_redirects=False)).status_code != 403
        ok_origin = await client.post(
            "/admin/maintenance/toggle", headers=ORIGIN, follow_redirects=False
        )
        assert ok_origin.status_code != 403
