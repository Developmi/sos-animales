"""Same-site check for state-changing requests made from our own pages."""

from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from app.config import settings


async def require_origin(request: Request) -> None:
    """Refuse any state-changing request that did not come from our own pages."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site = urlsplit(settings.BASE_URL)
    if request.headers.get("origin") != f"{site.scheme}://{site.netloc}":
        raise HTTPException(status_code=403, detail="Solicitud no permitida.")


async def require_admin_origin(request: Request) -> None:
    """`require_origin` for the /admin pages only; /auth/login keeps working without it."""
    if request.url.path.startswith("/admin/"):
        await require_origin(request)
