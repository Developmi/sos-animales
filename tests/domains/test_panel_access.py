"""An organization gets into its panel through a single-use link sent by email."""

import re
import time
from datetime import timedelta

import httpx
import jwt
import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.panel.models import PanelAudit
from app.domains.panel.session import sign_session
from app.shared import cache, turnstile
from app.shared.models.signed_token import SignedToken
from app.shared.signed_links import Purpose, create_link
from tests.conftest import ORIGIN, Sent, make_source, next_ip, sign_in

SENT_TEXT = "Si el correo pertenece a una organización verificada"


async def _ask(
    client: AsyncClient, address: str, ip: str | None = None
) -> httpx.Response:
    return await client.post(
        "/panel/acceso",
        data={"email": address},
        headers=ORIGIN | {"X-Forwarded-For": ip or next_ip()},
    )


async def _tokens(db: AsyncSession) -> int:
    return await db.scalar(select(func.count()).select_from(SignedToken)) or 0


def _link(outbox: Sent) -> str:
    match = re.search(r"http://localhost:8000(/panel/entrar/\S+)", outbox[-1][2])
    assert match
    return match.group(1)


@pytest.mark.asyncio
async def test_access_page_has_email_form_and_challenge(
    panel_client: AsyncClient,
) -> None:
    response = await panel_client.get("/panel/acceso")
    assert response.status_code == 200
    assert 'name="email"' in response.text
    assert "ts-widget" in response.text


@pytest.mark.asyncio
async def test_known_and_unknown_email_get_the_same_answer(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    await make_source(db_session, contact_email="Huellas@Example.org")
    unknown = await _ask(panel_client, "nadie@example.org")
    assert outbox == []
    known = await _ask(panel_client, " huellas@example.org ")
    assert known.status_code == unknown.status_code == 200
    assert known.text == unknown.text
    assert SENT_TEXT in known.text
    assert [to for to, _, _ in outbox] == ["Huellas@Example.org"]
    assert _link(outbox)


@pytest.mark.parametrize(
    "changes", [{"status": "pending"}, {"is_active": False}, {"status": "rejected"}]
)
@pytest.mark.asyncio
async def test_non_public_source_gets_no_link(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    changes: dict[str, object],
) -> None:
    await make_source(db_session, **changes)
    response = await _ask(panel_client, "huellas@example.org")
    assert SENT_TEXT in response.text
    assert outbox == []


@pytest.mark.asyncio
async def test_refused_challenge_sends_nothing(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await make_source(db_session)
    monkeypatch.setattr(
        turnstile,
        "transport",
        httpx.MockTransport(lambda _: httpx.Response(200, json={"success": False})),
    )
    response = await panel_client.post(
        "/panel/acceso",
        data={"email": "huellas@example.org", "cf-turnstile-response": "bad"},
        headers=ORIGIN,
    )
    assert response.status_code == 403
    assert outbox == []


@pytest.mark.parametrize("address", ["huellas@example.org", "nadie@example.org"])
@pytest.mark.asyncio
async def test_three_requests_per_email_per_hour(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent, address: str
) -> None:
    await make_source(db_session)
    for _ in range(3):
        assert (await _ask(panel_client, address)).status_code == 200
    assert (await _ask(panel_client, address)).status_code == 429
    assert len(outbox) == (3 if address.startswith("huellas") else 0)


@pytest.mark.asyncio
async def test_ten_requests_per_network_per_hour(
    panel_client: AsyncClient, outbox: Sent
) -> None:
    network = next_ip().rsplit(".", 1)[0]
    for i in range(10):
        response = await _ask(panel_client, f"a{i}@example.org", f"{network}.{i + 1}")
        assert response.status_code == 200
    blocked = await _ask(panel_client, "b@example.org", f"{network}.99")
    assert blocked.status_code == 429


@pytest.mark.parametrize("down", ["unreachable", "missing"])
@pytest.mark.asyncio
async def test_access_fails_closed_without_valkey(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    monkeypatch: pytest.MonkeyPatch,
    down: str,
) -> None:
    await make_source(db_session)
    broken = Redis.from_url("redis://localhost:1/0") if down == "unreachable" else None
    monkeypatch.setattr(cache, "valkey_client", broken)
    response = await _ask(panel_client, "huellas@example.org")
    assert response.status_code == 503
    assert outbox == []
    assert await _tokens(db_session) == 0


@pytest.mark.asyncio
async def test_opening_the_link_creates_no_session(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    await make_source(db_session)
    await _ask(panel_client, "huellas@example.org")
    path = _link(outbox)
    for _ in range(2):
        response = await panel_client.get(path)
        assert response.status_code == 200
        assert f'action="{path}"' in response.text
        assert "set-cookie" not in response.headers
    # no-referrer would make browsers post "Origin: null"
    assert response.headers["Referrer-Policy"] == "same-origin"
    assert response.headers["Cache-Control"] == "no-store"
    assert (await panel_client.get("/panel")).status_code == 303


@pytest.mark.asyncio
async def test_link_opens_the_session_once(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    source = await make_source(db_session)
    await _ask(panel_client, "huellas@example.org")
    path = _link(outbox)
    response = await panel_client.post(path, headers=ORIGIN)
    assert response.status_code == 303
    assert response.headers["location"] == "/panel"
    cookie = response.headers["set-cookie"].lower()
    for attribute in ("sos_panel=", "httponly", "samesite=strict", "path=/panel"):
        assert attribute in cookie
    assert "max-age=7200" in cookie
    assert "secure" not in cookie
    panel = await panel_client.get("/panel")
    assert panel.status_code == 200
    assert source.name in panel.text
    actions = await db_session.scalars(
        select(PanelAudit.action).where(PanelAudit.source_id == source.id)
    )
    assert list(actions) == ["login"]

    panel_client.cookies.clear()
    again = await panel_client.post(path, headers=ORIGIN)
    assert again.status_code == 410
    assert "set-cookie" not in again.headers
    assert (await panel_client.get(path)).status_code == 410


@pytest.mark.asyncio
async def test_session_cookie_is_secure_in_production(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await make_source(db_session)
    await _ask(panel_client, "huellas@example.org")
    monkeypatch.setattr(settings, "APP_ENV", "production")
    response = await panel_client.post(_link(outbox), headers=ORIGIN)
    assert "secure" in response.headers["set-cookie"].lower()


@pytest.mark.asyncio
async def test_link_of_another_purpose_or_hidden_source_is_refused(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    other = await create_link(
        db_session, Purpose.REPORT_REVIEW, "source", source.id, timedelta(hours=1)
    )
    hidden = await make_source(db_session, status="pending")
    stale = await create_link(
        db_session, Purpose.PANEL_LOGIN, "source", hidden.id, timedelta(hours=1)
    )
    await db_session.commit()
    for token in (other, stale, "forged.1.x"):
        response = await panel_client.post(f"/panel/entrar/{token}", headers=ORIGIN)
        assert response.status_code == 410
        assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "null"},
        {"Origin": "http://evil.example"},
        {"Origin": "http://localhost:8000.evil.example"},
        {"Origin": "https://localhost:8000"},
        {"Referer": "http://localhost:8000/panel"},
    ],
)
@pytest.mark.asyncio
async def test_every_panel_post_needs_our_origin(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    headers: dict[str, str],
) -> None:
    source = await make_source(db_session)
    token = await create_link(
        db_session, Purpose.PANEL_LOGIN, "source", source.id, timedelta(minutes=15)
    )
    await db_session.commit()
    for path in (f"/panel/entrar/{token}", "/panel/acceso", "/panel/salir"):
        response = await panel_client.post(
            path, data={"email": "huellas@example.org"}, headers=headers
        )
        assert response.status_code == 403
        assert "set-cookie" not in response.headers
    assert outbox == []
    # the refused requests did not spend the link
    ok = await panel_client.post(f"/panel/entrar/{token}", headers=ORIGIN)
    assert ok.status_code == 303


@pytest.mark.parametrize("kind", ["expired", "forged", "other_source", "garbage"])
@pytest.mark.asyncio
async def test_bad_session_goes_back_to_access(
    panel_client: AsyncClient, db_session: AsyncSession, kind: str
) -> None:
    source = await make_source(db_session)
    other = await make_source(db_session)
    future = int(time.time()) + 600
    valid = sign_session(source.id, future)
    value = {
        "expired": sign_session(source.id, int(time.time()) - 1),
        "forged": valid[:-1] + ("0" if valid[-1] != "0" else "1"),
        "other_source": f"{other.id}.{valid.split('.', 1)[1]}",
        "garbage": "a.b.ñ",
    }[kind]
    response = await panel_client.get(
        "/panel", headers={b"Cookie": f"sos_panel={value}".encode()}
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/panel/acceso"


@pytest.mark.parametrize("changes", [{"status": "rejected"}, {"is_active": False}])
@pytest.mark.asyncio
async def test_session_ends_when_the_source_stops_being_public(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    changes: dict[str, object],
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    assert (await panel_client.get("/panel")).status_code == 200
    for key, value in changes.items():
        setattr(source, key, value)
    await db_session.commit()
    assert (await panel_client.get("/panel")).status_code == 303


@pytest.mark.asyncio
async def test_sign_out_removes_the_cookie(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    response = await panel_client.post("/panel/salir", headers=ORIGIN)
    assert response.status_code == 303
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert "path=/panel" in response.headers["set-cookie"].lower()
    assert (await panel_client.get("/panel")).status_code == 303


async def _admin(client: AsyncClient) -> None:
    token = jwt.encode({"sub": "admin"}, settings.JWT_SECRET, algorithm="HS256")
    client.cookies.set("access_token", token)
    client.headers["Origin"] = ORIGIN["Origin"]


@pytest.mark.asyncio
async def test_admin_sends_an_access_link(
    panel_client: AsyncClient, db_session: AsyncSession, outbox: Sent
) -> None:
    source = await make_source(db_session)
    path = f"/admin/sources/{source.id}/access-link"
    assert (await panel_client.post(path, headers=ORIGIN)).status_code == 302
    assert outbox == []
    await _admin(panel_client)
    form = await panel_client.get(f"/admin/sources/{source.id}/edit")
    assert f'action="{path}"' in form.text
    assert "Enviar enlace de acceso" in form.text
    response = await panel_client.post(path)
    assert response.status_code == 303
    assert [to for to, _, _ in outbox] == ["huellas@example.org"]
    entered = await panel_client.post(_link(outbox), headers=ORIGIN)
    assert entered.status_code == 303


@pytest.mark.parametrize("changes", [{"status": "pending"}, {"contact_email": None}])
@pytest.mark.asyncio
async def test_admin_cannot_send_a_link_that_would_not_work(
    panel_client: AsyncClient,
    db_session: AsyncSession,
    outbox: Sent,
    changes: dict[str, object],
) -> None:
    source = await make_source(db_session, **changes)
    await _admin(panel_client)
    response = await panel_client.post(f"/admin/sources/{source.id}/access-link")
    assert response.status_code == 400
    assert outbox == []


@pytest.mark.asyncio
async def test_sign_out_revokes_a_copied_cookie(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    other = await make_source(db_session)
    await sign_in(panel_client, db_session, other)
    other_cookie = panel_client.cookies.get("sos_panel")
    panel_client.cookies.clear()
    await sign_in(panel_client, db_session, source)
    copied = panel_client.cookies.get("sos_panel")

    await panel_client.post("/panel/salir", headers=ORIGIN)
    panel_client.cookies.clear()

    replay = await panel_client.get("/panel", headers={"Cookie": f"sos_panel={copied}"})
    assert replay.status_code == 303
    assert replay.headers["location"] == "/panel/acceso"
    untouched = await panel_client.get(
        "/panel", headers={"Cookie": f"sos_panel={other_cookie}"}
    )
    assert untouched.status_code == 200
    await sign_in(panel_client, db_session, source)
    assert (await panel_client.get("/panel")).status_code == 200


@pytest.mark.asyncio
async def test_a_revoked_cookie_cannot_sign_out_the_new_session(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    copied = panel_client.cookies.get("sos_panel")
    await panel_client.post("/panel/salir", headers=ORIGIN)
    await sign_in(panel_client, db_session, source)
    current = panel_client.cookies.get("sos_panel")
    panel_client.cookies.clear()

    await panel_client.post(
        "/panel/salir", headers=ORIGIN | {"Cookie": f"sos_panel={copied}"}
    )
    response = await panel_client.get(
        "/panel", headers={"Cookie": f"sos_panel={current}"}
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_sign_out_revokes_while_the_organization_is_hidden(
    panel_client: AsyncClient, db_session: AsyncSession
) -> None:
    source = await make_source(db_session)
    await sign_in(panel_client, db_session, source)
    copied = panel_client.cookies.get("sos_panel")
    source.is_active = False
    await db_session.commit()
    await panel_client.post("/panel/salir", headers=ORIGIN)
    source.is_active = True
    await db_session.commit()
    panel_client.cookies.clear()

    replay = await panel_client.get("/panel", headers={"Cookie": f"sos_panel={copied}"})
    assert replay.status_code == 303
