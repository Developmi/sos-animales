"""Cloudflare Turnstile: server-side check of public form submissions."""

import logging
import uuid

import httpx
from fastapi import HTTPException, Request

from app.config import settings
from app.shared.metrics import TURNSTILE_REJECTED
from app.shared.security import get_client_ip

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
# Replaced by tests to answer without the network
transport: httpx.AsyncBaseTransport | None = None


async def verify_turnstile(token: str | None, remote_ip: str) -> bool:
    """True when the challenge passed.

    Production fails closed. Development lets a missing token or an unreachable
    service through, so the app works offline; a refused token is always refused.
    """
    lenient = settings.APP_ENV != "production"
    if not token:
        return lenient
    try:
        async with httpx.AsyncClient(transport=transport, timeout=5.0) as client:
            response = await client.post(
                SITEVERIFY_URL,
                data={
                    "secret": settings.TURNSTILE_SECRET_KEY,
                    "response": token,
                    "remoteip": remote_ip,
                    "idempotency_key": str(uuid.uuid4()),
                },
            )
            response.raise_for_status()
            return response.json().get("success") is True
    except (httpx.HTTPError, ValueError):
        logger.warning("Turnstile verification unavailable", exc_info=True)
        return lenient


async def require_turnstile(request: Request) -> None:
    """Route dependency: 403 unless the form carries a valid challenge."""
    token = (await request.form()).get("cf-turnstile-response")
    if not await verify_turnstile(
        token if isinstance(token, str) else None, get_client_ip(request)
    ):
        TURNSTILE_REJECTED.inc()
        raise HTTPException(
            status_code=403,
            detail="No fue posible verificar que eres una persona. Recarga la página e intenta de nuevo.",
        )
