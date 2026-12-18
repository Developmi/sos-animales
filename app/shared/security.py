"""Shared security and cryptographic utilities.

- check_create_update_rate_limit: limits creation of community reports per actor and target entity.
- check_action_rate_limit: generic sliding/window rate limiter for public write endpoints.
- get_client_ip: resolves real client IP behind trusted reverse proxies (TRUSTED_PROXY_IPS CIDR).

All Valkey keys and in-memory fallbacks store ONLY irreversible daily-salted HMAC-SHA256 digests
(`anonymize_ip`), never raw plaintext IP addresses (Ley 1581 de 2012 / GDPR Recital 49 compliance).
"""

import logging
import time
from typing import Any

from app.shared import cache, geo
from app.shared.ip_privacy import anonymize_ip, resolve_trusted_client_ip

logger = logging.getLogger(__name__)

# ponytail: in-memory fallback when Valkey is down, keyed by anonymized digest
_create_update_fallback: dict[tuple[str, str], float] = {}
_action_fallback: dict[tuple[str, str], list[float]] = {}


def get_client_ip(request: Any) -> str:
    """Resolve real client IP accounting for trusted reverse proxy headers (TRUSTED_PROXY_IPS)."""
    return resolve_trusted_client_ip(request)


async def check_create_update_rate_limit(
    ip: str,
    campaign_id: int | None = None,
    animal_id: int | None = None,
    window_seconds: int = 900,
    voter_token: str | None = None,
) -> bool:
    """Verify if an actor can submit a new community report for a given campaign or animal."""
    ip_hash = anonymize_ip(ip)
    target_key = (
        f"campaign:{campaign_id}" if campaign_id is not None else f"animal:{animal_id}"
    )
    key = f"create_update_rate_limit:{ip_hash}:{target_key}"
    voter_key = (
        f"create_update_rate_limit:voter:{voter_token}:{target_key}"
        if voter_token
        else None
    )
    valkey = cache.valkey_client or geo.valkey_client
    try:
        if valkey is None:
            raise RuntimeError("Valkey client not initialized")
        if voter_key is not None and await valkey.exists(voter_key) > 0:
            return False
        was_set = await valkey.set(key, "1", ex=window_seconds, nx=True)
        if was_set is not True:
            return False
        if voter_key is not None:
            await valkey.set(voter_key, "1", ex=window_seconds, nx=True)
        return True
    except Exception as e:
        logger.warning(
            "Valkey unreachable in check_create_update_rate_limit, using memory fallback: %s",
            e,
        )
        now = time.time()
        mem_key = (ip_hash, target_key)
        voter_mem_key = (f"voter:{voter_token}", target_key) if voter_token else None
        if (
            mem_key in _create_update_fallback
            and now - _create_update_fallback[mem_key] < window_seconds
        ):
            return False
        if (
            voter_mem_key is not None
            and voter_mem_key in _create_update_fallback
            and now - _create_update_fallback[voter_mem_key] < window_seconds
        ):
            return False
        _create_update_fallback[mem_key] = now
        if voter_mem_key is not None:
            _create_update_fallback[voter_mem_key] = now
        if len(_create_update_fallback) > 1000:
            stale = [
                k
                for k, v in _create_update_fallback.items()
                if now - v >= window_seconds
            ]
            for k in stale:
                del _create_update_fallback[k]
        return True


async def check_action_rate_limit(
    ip: str,
    action_scope: str,
    max_attempts: int = 5,
    window_seconds: int = 900,
) -> bool:
    """Generic sliding/counter rate limit for public write endpoints (e.g. animal creation, source registration, freshness)."""
    ip_hash = anonymize_ip(ip)
    key = f"action_rate_limit:{action_scope}:{ip_hash}"
    valkey = cache.valkey_client or geo.valkey_client
    now = time.time()
    try:
        if valkey is None:
            raise RuntimeError("Valkey client not initialized")
        count = await valkey.incr(key)
        if count == 1:
            await valkey.expire(key, window_seconds)
        return int(count) <= max_attempts
    except Exception as e:
        logger.warning(
            "Valkey unreachable in check_action_rate_limit (%s), using memory fallback: %s",
            action_scope,
            e,
        )
        mem_key = (action_scope, ip_hash)
        history = [
            t for t in _action_fallback.get(mem_key, []) if now - t < window_seconds
        ]
        if len(history) >= max_attempts:
            _action_fallback[mem_key] = history
            return False
        history.append(now)
        _action_fallback[mem_key] = history
        if len(_action_fallback) > 1000:
            stale = [
                k
                for k, v in _action_fallback.items()
                if not any(now - t < window_seconds for t in v)
            ]
            for k in stale:
                del _action_fallback[k]
        return True
