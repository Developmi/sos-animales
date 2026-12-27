"""FastAPI application entrypoint. Mounts StaticFiles and domain routers:

- /sources — registration and verification of shelters and rescuers
- /sterilization — campaigns and fixed sterilization points
- /animals — adoption profiles
- /community — community updates and reports
- /verification — veterinary inspection and auditing workflows
- /auth — administration authentication and dashboard
"""

import asyncio
import logging
import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request, status
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from markupsafe import escape
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.config import settings
from app.database import engine, get_db
from app.domains.animals.router import router as animals_router
from app.domains.auth.router import router as auth_router
from app.domains.community.review_router import router as review_router
from app.domains.community.router import router as community_router
from app.domains.opendata.router import router as opendata_router
from app.domains.panel.router import router as panel_router
from app.domains.panel.session import PanelLoginRequired
from app.domains.sources.router import router as sources_router
from app.domains.sterilization.router import router as sterilization_router
from app.domains.sterilization.tools import find_nearby_campaigns
from app.domains.verification.router import router as verification_router
from app.seo import router as seo_router
from app.shared import cache, geo, log_redaction, maintenance, metrics
from app.shared.clock import month_abbr_es
from app.shared.legal import LEGAL_VERSION, effective_date_es
from app.shared.templating import site_templates

# ── Global Logging Configuration ──────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

log_redaction.install()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize Valkey and verify PostgreSQL connection on startup; clean up on shutdown."""
    # 1. Startup: Verify PostgreSQL readiness
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
        logger.info("PostgreSQL database connection verified and healthy")
    except Exception as e:
        logger.error("Failed to connect to PostgreSQL on startup: %s", e)

    # 2. Startup: initialize Valkey client via cache module
    valkey_client = cache.init_valkey(settings.VALKEY_URL)
    geo.valkey_client = valkey_client  # keep backwards compatibility with geo module
    app.state.valkey = valkey_client
    try:
        await valkey_client.ping()
        logger.info("Valkey connected and responsive")
    except Exception as e:
        logger.warning(
            "Valkey not reachable on startup (%s); client retained for auto-reconnect",
            e,
        )
    stop_metrics = metrics.serve(settings.METRICS_PORT)
    yield
    # Shutdown
    stop_metrics()
    await cache.close_valkey()
    geo.valkey_client = None
    await engine.dispose()


# Template engine configuration
templates = site_templates(directory="app/shared/templates")
templates.env.globals["settings"] = settings
templates.env.globals["legal_version"] = LEGAL_VERSION
templates.env.globals["legal_effective_date"] = effective_date_es()
templates.env.globals["month_abbr_es"] = month_abbr_es


class MaintenanceMiddleware(BaseHTTPMiddleware):
    """Intercepts incoming traffic and returns 503 when maintenance mode is active.

    Exempts operational and critical paths:
    - /health/* (probes must always report container responsiveness)
    - /auth/* and /admin/* (operators must be able to log in and toggle maintenance)
    - /static/* (stylesheets and assets for the maintenance UI)
    - Standard crawler files (/favicon.ico, /robots.txt)
    """

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path

        if (
            path.startswith("/health/")
            or path.startswith("/auth/")
            or path.startswith("/admin/")
            or path.startswith("/static/")
            or path in ("/favicon.ico", "/robots.txt")
        ):
            return await call_next(request)

        if await maintenance.is_maintenance_active():
            accept_header = request.headers.get("accept", "")
            retry_after = "300"

            if "application/json" in accept_header and "text/html" not in accept_header:
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={
                        "detail": "Servicio temporalmente en pausa técnica por mantenimiento",
                        "retry_after": int(retry_after),
                    },
                    headers={"Retry-After": retry_after},
                )

            return templates.TemplateResponse(
                request=request,
                name="maintenance.html",
                context={},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                headers={"Retry-After": retry_after},
            )

        return await call_next(request)


def api_docs_urls(app_env: str) -> dict[str, None]:
    """Hide the generated API documentation in production."""
    if app_env == "production":
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {}


app = FastAPI(
    title="SOS Animales",
    version="1.4.1",
    lifespan=lifespan,
    **api_docs_urls(settings.APP_ENV),  # type: ignore[arg-type]
)

# Maintenance interceptor: outer layer behind proxy headers
app.add_middleware(MaintenanceMiddleware)

# Reverse proxy header support (X-Forwarded-For / X-Forwarded-Proto) via validated CIDR ranges
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.TRUSTED_PROXY_IPS)

# Added last, so it is outermost and also sees maintenance responses
app.add_middleware(metrics.MetricsMiddleware)

app.include_router(seo_router)
app.include_router(opendata_router)
app.include_router(sources_router)
app.include_router(sterilization_router)
app.include_router(animals_router)
app.include_router(community_router)
app.include_router(verification_router)
app.include_router(review_router)
app.include_router(panel_router)
app.include_router(auth_router)

app.mount("/static", StaticFiles(directory="app/static"), name="static")
if settings.APP_ENV == "development":
    # Browsers refuse webp served as octet-stream under nosniff.
    mimetypes.add_type("image/webp", ".webp")
    try:
        Path(settings.MEDIA_LOCAL_DIR).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # read-only filesystem: /media answers 404 instead of crashing
    else:
        app.mount(
            "/media",
            StaticFiles(directory=settings.MEDIA_LOCAL_DIR),
            name="media",
        )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    """Official SOS Animales favicon."""
    return FileResponse("app/static/favicon.ico")


@app.get("/", response_class=HTMLResponse)
async def home_page(
    request: Request, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    """Home landing page, with the next published campaign when there is one."""
    try:
        upcoming = await find_nearby_campaigns(db, limit=1)
    except Exception:
        logger.warning("Home: could not load the next campaign", exc_info=True)
        upcoming = []
    return templates.TemplateResponse(
        request=request,
        name="home.html",
        context={"next_campaign": upcoming[0] if upcoming else None},
    )


# --- SRE Health & Diagnostics Endpoints ---
@app.get("/health/live", tags=["health"])
async def liveness_probe() -> JSONResponse:
    """Liveness probe returning 200 OK when FastAPI event loop is responsive."""
    return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "alive"})


@app.get("/health/ready", tags=["health"])
async def readiness_probe(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Readiness probe verifying PostgreSQL and Valkey active connectivity."""
    checks: dict[str, str] = {"database": "unknown", "valkey": "unknown"}
    is_ready = True

    # Check PostgreSQL connection
    try:
        await asyncio.wait_for(db.execute(text("SELECT 1")), timeout=2.0)
        checks["database"] = "ok"
    except Exception as e:
        logger.error("Readiness check: PostgreSQL unhealthy: %s", e)
        checks["database"] = f"unhealthy: {type(e).__name__}"
        is_ready = False

    # Check Valkey cache connection
    try:
        if cache.valkey_client is not None:
            await asyncio.wait_for(cache.valkey_client.ping(), timeout=1.0)
            checks["valkey"] = "ok"
        else:
            checks["valkey"] = "degraded (not initialized)"
    except Exception as e:
        logger.warning("Readiness check: Valkey degraded: %s", e)
        checks["valkey"] = f"degraded: {type(e).__name__}"

    http_status = (
        status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse(
        status_code=http_status,
        content={"status": "ready" if is_ready else "not_ready", "checks": checks},
    )


# --- HTMX diagnostic test endpoint ---
@app.get("/api/ping-htmx", response_class=HTMLResponse)
async def ping_htmx() -> Response:
    """Return HTML fragment for HTMX ping check."""
    return HTMLResponse(
        "<article><header>¡Éxito!</header>HTMX se comunicó con FastAPI y trajo este fragmento sin recargar la página. 🚀</article>"
    )


@app.get("/acerca", response_class=HTMLResponse)
async def about(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "about.html", {})


@app.get("/legal/privacy", response_class=HTMLResponse)
async def privacy_policy(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "legal/privacy_policy.html", {})


@app.get("/legal/cookies", response_class=HTMLResponse)
async def cookies_policy(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "legal/cookies_policy.html", {})


@app.get("/legal/terms", response_class=HTMLResponse)
async def terms_of_use(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "legal/terms_of_use.html", {})


@app.get("/legal/data-processing", response_class=HTMLResponse)
async def data_processing_consent(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "legal/data_processing_consent.html", {})


def _htmx_alert(message: str, status_code: int) -> HTMLResponse:
    """The message of a refused HTMX form, placed at the top of that form so the visitor keeps their input."""
    return HTMLResponse(
        content=f"<div class='alert-box' role='alert' style='color: #E11D48; padding: 12px; background: #FFF1F2; border-radius: 8px; margin-bottom: 12px;'>{escape(message)}</div>",
        status_code=status_code,
        headers={"HX-Retarget": "closest form", "HX-Reswap": "afterbegin"},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> Response:
    if exc.status_code == 404:
        logger.warning("404 not found: %s %s", request.method, request.url.path)
        return templates.TemplateResponse(
            request, "error_404.html", {"request": request}, status_code=404
        )
    if exc.status_code == 401:
        logger.info(
            "401 unauthorised, redirecting to login: %s %s",
            request.method,
            request.url.path,
        )
        return RedirectResponse(url="/auth/login", status_code=302)

    logger.warning(
        "HTTP %d error on %s %s: %s",
        exc.status_code,
        request.method,
        request.url.path,
        exc.detail,
    )
    detail_msg = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    if request.headers.get("hx-request") == "true":
        return _htmx_alert(detail_msg, exc.status_code)
    if "text/html" in request.headers.get("accept", ""):
        return HTMLResponse(
            content=f"""<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Error {exc.status_code} | SOS Animales</title>
    <link rel="stylesheet" href="/static/css/sos-animales.css">
</head>
<body>
    <main class="container" style="padding-top: 3rem;">
        <article style="text-align: center;">
            <header><h1>{exc.status_code}</h1><h2>Error</h2></header>
            <p>{escape(detail_msg)}</p>
            <a href="/" role="button">← Volver al inicio</a>
        </article>
    </main>
</body>
</html>""",
            status_code=exc.status_code,
        )
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(PanelLoginRequired)
async def panel_login_handler(request: Request, exc: PanelLoginRequired) -> Response:
    return RedirectResponse(url="/panel/acceso", status_code=303)


@app.exception_handler(ValidationError)
async def validation_exception_handler(
    request: Request, exc: ValidationError
) -> Response:
    logger.warning(
        "Validation error on %s %s: %s", request.method, request.url.path, exc
    )
    if (
        "text/html" in request.headers.get("accept", "")
        or request.headers.get("hx-request") == "true"
    ):
        error_messages = [
            f"{err.get('loc', [''])[-1]}: {err.get('msg')}" for err in exc.errors()
        ]
        summary = "Datos inválidos: " + ", ".join(error_messages)
        if request.headers.get("hx-request") == "true":
            return _htmx_alert(summary, 422)
        return HTMLResponse(
            content=f"<div class='alert-box' style='color: #E11D48; padding: 12px; background: #FFF1F2; border-radius: 8px;'>{escape(summary)}</div>",
            status_code=422,
        )
    return JSONResponse(status_code=422, content={"detail": exc.errors()})


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception) -> Response:
    logger.exception(
        "Unhandled exception on %s %s: %s", request.method, request.url.path, exc
    )
    if "application/json" in request.headers.get(
        "accept", ""
    ) and "text/html" not in request.headers.get("accept", ""):
        return JSONResponse(
            status_code=500, content={"detail": "Error interno del servidor"}
        )
    return templates.TemplateResponse(
        request, "error_500.html", {"request": request}, status_code=500
    )
