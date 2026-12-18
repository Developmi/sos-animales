"""HTMX endpoints for the animals domain.

- GET /animals/new — creation form (sources/rescuers).
- POST /animals — create animal profile.
- GET /animals — catalog search filtered by municipality/species/status.
- GET /animals/{id} — detailed animal profile.
- POST /animals/{id}/adopt — mark animal as adopted with PIN.
"""

import logging
from datetime import date

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.animals.schemas import AdoptAction, AnimalCreate
from app.domains.animals.tools import (
    create_animal_profile,
    deactivate_animal_profile,
    get_animal_detail,
    list_animals_by_filters,
    mark_as_adopted,
    upload_multiple_photos,
    upload_photo_to_r2,
    validate_image_file,
)
from app.domains.sources.tools import get_public_source, public_sources_query
from app.shared.email import send_pin_email_sync
from app.shared.geo import get_grouped_municipalities
from app.shared.ip_privacy import is_terms_accepted
from app.shared.security import (
    check_action_rate_limit,
    check_pin_rate_limit,
    get_client_ip,
    record_failed_pin_attempt,
    reset_pin_attempts,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/animals", tags=["animals"])


def require_public_animal_form() -> None:
    if not settings.PUBLIC_ANIMAL_FORM:
        raise HTTPException(status_code=404, detail="Página no encontrada")


templates = Jinja2Templates(
    directory=["app/domains/animals/templates", "app/shared/templates"]
)
templates.env.globals["settings"] = settings


@router.get("/", response_class=HTMLResponse)
async def search_animals_page(request: Request) -> HTMLResponse:
    """Render base search landing page for animals in adoption."""
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@router.get("/list", response_class=HTMLResponse)
async def get_animals_list_htmx(
    request: Request,
    municipality: str | None = Query(None),
    species: str | None = Query(None),
    status: str = Query("available"),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """HTMX fragment returning the profile grid."""
    animals = await list_animals_by_filters(db, municipality, species, status=status)

    return templates.TemplateResponse(
        request=request, name="profile_list.html", context={"animals": animals}
    )


@router.get(
    "/new",
    response_class=HTMLResponse,
    dependencies=[Depends(require_public_animal_form)],
)
async def new_animal_form(
    request: Request,
    source_id: int | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Render form to publish an animal for adoption."""
    try:
        result = await db.execute(public_sources_query())
        sources = result.scalars().all()
        grouped = await get_grouped_municipalities(db)
    except Exception:
        sources = []
        grouped = {}
    return templates.TemplateResponse(
        request=request,
        name="profile_form.html",
        context={
            "sources": sources,
            "selected_source_id": source_id,
            "grouped_municipalities": grouped,
        },
    )


def _render_animal_error_card(title: str, message: str) -> str:
    return templates.get_template("animal_error_card.html").render(
        title=title, message=message
    )


def _render_animal_success_card(
    animal_id: int, animal_name: str, municipality: str, contact_email: str | None
) -> str:
    return templates.get_template("animal_success_card.html").render(
        animal_id=animal_id,
        animal_name=animal_name,
        municipality=municipality,
        contact_email=contact_email,
    )


@router.post(
    "/",
    response_class=HTMLResponse,
    dependencies=[Depends(require_public_animal_form)],
)
async def post_new_animal(
    request: Request,
    source_id: int = Form(...),
    name: str = Form(...),
    species: str = Form(...),
    municipality: str = Form(...),
    breed: str | None = Form(None),
    age_months: int | None = Form(None),
    age_years: int | None = Form(None),
    size: str | None = Form(None),
    is_sterilized: bool = Form(False),
    description: str | None = Form(None),
    foto: UploadFile = File(...),  # Primary (required)
    foto_2: UploadFile | None = File(None),  # Optional gallery photos
    foto_3: UploadFile | None = File(None),
    foto_4: UploadFile | None = File(None),
    foto_5: UploadFile | None = File(None),
    sexo: str | None = Form(None),
    fecha_nacimiento: date | None = Form(None),
    etapa_madurez: str | None = Form(None),
    condiciones_especiales: list[str] | None = Form(None),
    compatible_ninos: str | None = Form(None),
    compatible_otros_animales: str | None = Form(None),
    microchip: str | None = Form(None),
    source_url: str | None = Form(None),
    accept_terms: bool = Form(False),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Process form submission, upload photo, generate PIN, and persist to database."""
    if not is_terms_accepted(accept_terms):
        return HTMLResponse(
            content=_render_animal_error_card(
                "Consentimiento requerido",
                "Debes aceptar el tratamiento de datos personales conforme a la Ley 1581 de 2012 para publicar un caso.",
            ),
            status_code=400,
        )

    client_ip = get_client_ip(request)
    if not await check_action_rate_limit(
        client_ip, "animals_new", max_attempts=10, window_seconds=900
    ):
        return HTMLResponse(
            content=_render_animal_error_card(
                "Límite de publicaciones alcanzado",
                "Has realizado demasiadas publicaciones seguidas. Por seguridad espera 15 minutos antes de publicar otro caso.",
            ),
            status_code=429,
        )

    # 0. Only verified, active sources can receive animals
    source = await get_public_source(db, source_id)
    if not source:
        return HTMLResponse(
            content=_render_animal_error_card(
                "Fuente no disponible",
                "La entidad u organización seleccionada no se encuentra activa en el sistema.",
            ),
            status_code=400,
        )

    # 1. Fast image validation: ensure every file is an image and <= 5MB BEFORE any upload
    all_uploads = [
        f for f in [foto, foto_2, foto_3, foto_4, foto_5] if f and f.filename
    ]
    for upload in all_uploads:
        try:
            validate_image_file(upload)
        except ValueError as err:
            return HTMLResponse(
                content=_render_animal_error_card("Archivo no permitido", str(err)),
                status_code=400,
            )

    # 2. Upload mandatory primary photo and optional gallery photos
    try:
        foto_url = await upload_photo_to_r2(foto)
    except Exception:
        logger.exception("Photo upload failed")
        return HTMLResponse(
            content=_render_animal_error_card(
                "Error al procesar fotografía",
                "No pudimos guardar la foto. Intenta de nuevo más tarde.",
            ),
            status_code=500,
        )
    extras = [f for f in [foto_2, foto_3, foto_4, foto_5] if f and f.filename]
    fotos_urls_list = await upload_multiple_photos(extras, max_files=4)

    # 3. Explicit species validation before further processing
    if species not in ["canino", "felino"]:
        return HTMLResponse(
            content=_render_animal_error_card(
                "Especie inválida",
                "Por favor selecciona una especie válida (canino o felino).",
            ),
            status_code=400,
        )

    # 4. Age calculation: derive age_years if age_months is provided
    if age_months is not None and age_years is None:
        age_years = age_months // 12 if age_months >= 12 else 0

    # 5. Validate with Pydantic schema before delegating to tools
    try:
        animal_data = AnimalCreate(
            name=name,
            species=species,
            municipality=municipality,
            breed=breed,
            age_months=age_months,
            age_years=age_years,
            size=size,
            is_sterilized=is_sterilized,
            description=description,
            sexo=sexo,
            fecha_nacimiento=fecha_nacimiento,
            etapa_madurez=etapa_madurez,
            condiciones_especiales=condiciones_especiales or None,
            compatible_ninos={"true": True, "false": False}.get(compatible_ninos or ""),
            compatible_otros_animales={"true": True, "false": False}.get(
                compatible_otros_animales or ""
            ),
            microchip=microchip,
            source_url=source_url,
        )
    except Exception:
        logger.warning("Rejected animal form data", exc_info=True)
        return HTMLResponse(
            content=_render_animal_error_card(
                "Error en los datos ingresados", "Revisa los campos del formulario."
            ),
            status_code=400,
        )

    # 3. Persist entity in database and obtain PIN
    data_dict = animal_data.model_dump()
    data_dict["foto_urls"] = fotos_urls_list or None
    try:
        result = await create_animal_profile(db, source_id, data_dict, foto_url)
    except ValueError as e:
        return HTMLResponse(
            content=_render_animal_error_card("No fue posible crear el perfil", str(e)),
            status_code=400,
        )
    animal = result["animal"]
    pin = result["raw_pin"]

    # 4. Dispatch management PIN via email in background (zero plaintext exposure in HTML)
    contact_email = source.contact_email
    if contact_email:
        background_tasks.add_task(send_pin_email_sync, contact_email, animal.name, pin)
    else:
        logger.warning(
            "No contact email for source %s; animal PIN was not sent", source.id
        )

    # 5. Return success confirmation without exposing plaintext PIN
    return HTMLResponse(
        content=_render_animal_success_card(
            animal.id, animal.name, animal.municipality, contact_email
        )
    )


@router.get("/{animal_id}", response_class=HTMLResponse)
async def animal_detail_page(
    request: Request, animal_id: int, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    """Detailed profile view for an animal."""
    detail = await get_animal_detail(db, animal_id)

    if not detail:
        raise HTTPException(status_code=404, detail="Animal no encontrado")

    return templates.TemplateResponse(
        request=request,
        name="profile_detail.html",
        context={"animal": detail["animal"], "source": detail["source"]},
    )


@router.post("/{animal_id}/adopt", response_class=HTMLResponse)
async def adopt_animal(
    request: Request,
    animal_id: int,
    pin: str = Form(...),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    client_ip = get_client_ip(request)
    if not await check_pin_rate_limit(
        client_ip, animal_id, max_attempts=5, window_seconds=3600
    ):
        return HTMLResponse(
            content="<div class='alert-box' style='color: #E11D48; padding: 12px; background: #FFF1F2; border-radius: 8px;'>Demasiados intentos fallidos. Por seguridad, espera unos minutos antes de intentar de nuevo.</div>",
            status_code=429,
        )

    # Validate PIN with schema
    AdoptAction(pin=pin)
    success = await mark_as_adopted(db, animal_id, pin)

    if success:
        await reset_pin_attempts(client_ip, animal_id)
        return templates.TemplateResponse(
            request=request,
            name="adopt_success.html",
            context={"animal_id": animal_id},
        )
    else:
        await record_failed_pin_attempt(client_ip, animal_id, window_seconds=3600)
        return templates.TemplateResponse(
            request=request,
            name="adopt_error.html",
            context={},
        )


@router.post("/{animal_id}/deactivate", response_class=HTMLResponse)
async def deactivate_animal(
    request: Request,
    animal_id: int,
    pin: str = Form(...),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Verify PIN and deactivate/retire animal profile from public catalog."""
    client_ip = get_client_ip(request)
    if not await check_pin_rate_limit(
        client_ip, animal_id, max_attempts=5, window_seconds=3600
    ):
        return HTMLResponse(
            content="<div class='alert-box' style='color: #E11D48; padding: 12px; background: #FFF1F2; border-radius: 8px;'>Demasiados intentos fallidos. Por seguridad, espera unos minutos antes de intentar de nuevo.</div>",
            status_code=429,
        )

    # Validate PIN with schema
    AdoptAction(pin=pin)
    success = await deactivate_animal_profile(db, animal_id, pin)

    if success:
        await reset_pin_attempts(client_ip, animal_id)
        return HTMLResponse(
            content="<div class='alert-box' style='padding: 16px; background: #FFF1F2; color: #BE123C; border-radius: 8px; font-weight: 600;'>Esta publicación ha sido retirada exitosamente del catálogo público.</div>"
        )
    else:
        await record_failed_pin_attempt(client_ip, animal_id, window_seconds=3600)
        return templates.TemplateResponse(
            request=request,
            name="adopt_error.html",
            context={},
        )
