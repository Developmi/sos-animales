"""The panel session: a signed cookie, and the checks every panel request passes."""

import hashlib
import hmac
import time
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.sources.models import Source
from app.domains.sources.tools import get_public_source

COOKIE_NAME = "sos_panel"
COOKIE_PATH = "/panel"
SESSION_TTL = timedelta(hours=2)


class PanelLoginRequired(Exception):
    """No valid session: the visitor is sent to ask for a new link."""


def sign_session(source_id: int, expires: int) -> str:
    signature = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        f"panel:{source_id}:{expires}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{source_id}.{expires}.{signature}"


def _read_session(value: str) -> int | None:
    """The source id of an authentic, unexpired cookie."""
    try:
        source_text, expires_text, _ = value.split(".")
        source_id, expires = int(source_text), int(expires_text)
    except ValueError:
        return None
    if not hmac.compare_digest(
        value.encode("utf-8"), sign_session(source_id, expires).encode("utf-8")
    ):
        return None
    return source_id if expires > time.time() else None


def start_session(response: Response, source_id: int) -> None:
    seconds = int(SESSION_TTL.total_seconds())
    response.set_cookie(
        COOKIE_NAME,
        sign_session(source_id, int(time.time()) + seconds),
        max_age=seconds,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.APP_ENV == "production",
        samesite="strict",
    )


def end_session(response: Response) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.APP_ENV == "production",
        samesite="strict",
    )


async def require_origin(request: Request) -> None:
    """Refuse any state-changing request that did not come from our own pages."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site = urlsplit(settings.BASE_URL)
    if request.headers.get("origin") != f"{site.scheme}://{site.netloc}":
        raise HTTPException(status_code=403, detail="Solicitud no permitida.")


async def session_source(request: Request, db: AsyncSession) -> Source | None:
    """The signed-in organization, only while it is still verified and active."""
    source_id = _read_session(request.cookies.get(COOKIE_NAME, ""))
    return await get_public_source(db, source_id) if source_id is not None else None


async def panel_source(request: Request, db: AsyncSession = Depends(get_db)) -> Source:
    source = await session_source(request, db)
    if source is None:
        raise PanelLoginRequired
    return source
