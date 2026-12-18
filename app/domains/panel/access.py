"""Access links: who may ask for one, how often, and sending it."""

import hashlib
import hmac
from datetime import timedelta

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.sources.models import Source
from app.shared import cache, geo
from app.shared.email import send_email
from app.shared.ip_privacy import network_group
from app.shared.signed_links import Purpose, create_link

LINK_TTL = timedelta(minutes=15)
WINDOW_SECONDS = 3600
PER_NETWORK = 10
PER_EMAIL = 3


class LimiterUnavailable(Exception):
    """Valkey cannot count, so no link may be requested."""


def _digest(value: str) -> str:
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        f"panel:{value}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def allow_access_request(ip: str, email: str) -> bool:
    """Count the request per network and then per address. Fails closed."""
    client = cache.valkey_client or geo.valkey_client
    if client is None:
        raise LimiterUnavailable
    limits = (
        (f"panel_access:net:{_digest(network_group(ip))}", PER_NETWORK),
        (f"panel_access:email:{_digest(email)}", PER_EMAIL),
    )
    try:
        for key, limit in limits:
            pipe = client.pipeline()
            pipe.set(key, 0, ex=WINDOW_SECONDS, nx=True)
            pipe.incr(key)
            _, count = await pipe.execute()
            if int(count) > limit:
                return False
    except Exception as error:
        raise LimiterUnavailable from error
    return True


async def send_access_link(
    db: AsyncSession, source: Source, background: BackgroundTasks
) -> None:
    """Create a single-use link, commit, and email it to the organization."""
    token = await create_link(db, Purpose.PANEL_LOGIN, "source", source.id, LINK_TTL)
    await db.commit()
    background.add_task(
        send_email,
        str(source.contact_email),
        "Enlace de acceso a tu panel en SOS Animales",
        "panel_login",
        {
            "name": source.name,
            "link": f"{settings.BASE_URL.rstrip('/')}/panel/entrar/{token}",
        },
    )
