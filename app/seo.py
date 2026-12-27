"""Crawler files: robots.txt and sitemap.xml, always built from BASE_URL."""

from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.tools import list_animals_by_filters

router = APIRouter(include_in_schema=False)

CACHE = {"Cache-Control": "public, max-age=3600"}
SITEMAP_LIMIT = 5000  # the protocol allows 50,000 URLs per file
PRIVATE_PATHS = ("/panel", "/admin", "/auth", "/api")
STATIC_PATHS = (
    "/",
    "/acerca",
    "/animals/",
    "/sources",
    "/campaigns",
    "/legal/privacy",
    "/legal/terms",
    "/legal/cookies",
    "/legal/data-processing",
)


def _origin() -> str:
    return str(settings.BASE_URL).rstrip("/")


@router.get("/robots.txt")
async def robots() -> PlainTextResponse:
    lines = ["User-agent: *", *(f"Disallow: {path}" for path in PRIVATE_PATHS)]
    lines += ["", f"Sitemap: {_origin()}/sitemap.xml", ""]
    return PlainTextResponse("\n".join(lines), headers=CACHE)


@router.get("/sitemap.xml")
async def sitemap(db: AsyncSession = Depends(get_db)) -> Response:
    origin = _origin()
    animals = await list_animals_by_filters(db, limit=SITEMAP_LIMIT)
    paths = [*STATIC_PATHS, *(f"/animals/{animal.id}" for animal in animals)]
    urls = "".join(f"<url><loc>{escape(origin + path)}</loc></url>" for path in paths)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    )
    return Response(xml, media_type="application/xml", headers=CACHE)
