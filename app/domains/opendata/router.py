"""Public records as CSV files, licensed CC BY 4.0.

Only what is already public, without contact columns or long free text. Emails
and Colombian phone numbers typed into the other text fields are replaced.
"""

import csv
import io
import re
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import Row, Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.models import AnimalProfile
from app.domains.animals.tools import is_listed_animal
from app.domains.sources.models import Source
from app.domains.sources.tools import is_public_source
from app.domains.sterilization.models import Campaign
from app.shared.templating import site_templates

router = APIRouter(prefix="/datos", tags=["open data"])
templates = site_templates(
    directory=["app/domains/opendata/templates", "app/shared/templates"]
)
templates.env.globals["settings"] = settings

Query = Callable[[], Select[*tuple[Any, ...]]]


def _animals() -> Select[*tuple[Any, ...]]:
    return (
        select(
            AnimalProfile.id,
            AnimalProfile.name.label("nombre"),
            AnimalProfile.species.label("especie"),
            AnimalProfile.breed.label("raza"),
            AnimalProfile.age_months.label("edad_meses"),
            AnimalProfile.size.label("tamano"),
            AnimalProfile.sexo,
            AnimalProfile.is_sterilized.label("esterilizado"),
            AnimalProfile.municipality.label("municipio"),
            AnimalProfile.status.label("estado"),
            Source.name.label("organizacion"),
            AnimalProfile.created_at.label("publicado"),
        )
        .join(Source, AnimalProfile.source_id == Source.id)
        .where(is_public_source(), is_listed_animal())
        .order_by(AnimalProfile.id)
    )


def _campaigns() -> Select[*tuple[Any, ...]]:
    # Same rule as the public search: unconfirmed jornadas are hidden
    cutoff = datetime.now(UTC) - timedelta(days=settings.FRESHNESS_HIDE_DAYS)
    confirmed = func.coalesce(Campaign.last_confirmed_at, Campaign.created_at)
    return (
        select(
            Campaign.id,
            Campaign.title.label("titulo"),
            Campaign.municipality.label("municipio"),
            Campaign.address.label("direccion"),
            Campaign.starts_at.label("inicia"),
            Campaign.species.label("especies"),
            Campaign.capacity.label("cupos"),
            Campaign.is_free.label("gratuita"),
            Campaign.status.label("estado"),
            Source.name.label("organizacion"),
        )
        .join(Source, Campaign.source_id == Source.id)
        .where(
            is_public_source(),
            or_(Campaign.status != "scheduled", confirmed >= cutoff),
        )
        .order_by(Campaign.id)
    )


def _sources() -> Select[*tuple[Any, ...]]:
    return (
        select(
            Source.id,
            Source.name.label("nombre"),
            Source.type.label("tipo"),
            Source.municipality.label("municipio"),
            Source.department.label("departamento"),
            Source.verified_at.label("verificada"),
        )
        .where(is_public_source())
        .order_by(Source.id)
    )


# File name -> (query, path of each record's page)
DATASETS: dict[str, tuple[Query, str]] = {
    "animales": (_animals, "/animals"),
    "campanas": (_campaigns, "/sterilization/campaigns"),
    "fundaciones": (_sources, "/sources"),
}


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONES = (
    # Ten digits or more: mobiles and landlines, with or without the country code
    re.compile(r"(?<!\d)\+?\(?\d(?:[ ().-]{0,2}\d){9,}(?!\d)"),
    # Seven digit local numbers; "#" and hyphens around them mean an address
    re.compile(r"(?<![\d#-])\d{3}[ .-]?\d{4}(?![\d-])"),
)


def _redact(text: str) -> str:
    text = EMAIL.sub("[correo oculto]", text)
    for phone in PHONES:
        text = phone.sub("[teléfono oculto]", text)
    return text


def _cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "si" if value else "no"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        value = " ".join(value)
    if isinstance(value, str):
        value = _redact(value)
    # A leading sign would be run as a formula by spreadsheets
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


def _line(values: list[object]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow(values)
    return buffer.getvalue()


async def _csv(
    db: AsyncSession, query: Select[*tuple[Any, ...]], path: str
) -> AsyncIterator[str]:
    result = await db.stream(query)
    yield _line([*result.keys(), "url"])
    base = f"{settings.BASE_URL.rstrip('/')}{path}"
    row: Row[Any]
    async for row in result:
        yield _line([*(_cell(value) for value in row), f"{base}/{row.id}"])


@router.get("", response_class=HTMLResponse)
async def data_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request, name="datos.html", context={"datasets": list(DATASETS)}
    )


@router.get("/{name}.csv")
async def download(name: str, db: AsyncSession = Depends(get_db)) -> StreamingResponse:
    if name not in DATASETS:
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    query, path = DATASETS[name]
    return StreamingResponse(
        _csv(db, query(), path),
        media_type="text/csv; charset=utf-8",
        headers={
            "Cache-Control": "public, max-age=3600",
            "Content-Disposition": f'attachment; filename="sos-animales-{name}.csv"',
        },
    )
