"""Prometheus metrics, served on their own port that the proxy does not publish."""

import logging
import time
from collections.abc import Callable

from prometheus_client import Counter, Histogram, start_http_server
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

REQUESTS = Counter("sos_http_requests", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("sos_http_request_seconds", "HTTP request duration", ["route"])
EMAILS = Counter("sos_emails", "Transactional emails", ["result"])
TURNSTILE_REJECTED = Counter("sos_turnstile_rejected", "Refused challenges")

METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}


class MetricsMiddleware:
    """Count by route template, never by raw path, to keep the labels bounded."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            method = scope["method"] if scope["method"] in METHODS else "OTHER"
            REQUESTS.labels(method, route, str(status)).inc()
            LATENCY.labels(route).observe(time.perf_counter() - started)


def serve(port: int) -> Callable[[], None]:
    """Start the metrics server and return the function that stops it."""
    if not port:
        return lambda: None
    try:
        server, thread = start_http_server(port)
    except OSError:
        # With several workers only the first one gets the port
        logger.warning("Metrics port %d is not available", port, exc_info=True)
        return lambda: None

    def stop() -> None:
        server.shutdown()
        server.server_close()
        thread.join()

    return stop
