"""Templates shared by the panel routers."""

from fastapi import Request
from fastapi.responses import HTMLResponse

from app.config import settings
from app.shared.templating import site_templates

templates = site_templates(
    directory=["app/domains/panel/templates", "app/shared/templates"]
)
templates.env.globals["settings"] = settings


def page(
    request: Request, name: str, status_code: int = 200, **context: object
) -> HTMLResponse:
    response = templates.TemplateResponse(
        request=request, name=name, context=context, status_code=status_code
    )
    # The login token is in the URL, so it must not travel to other sites.
    # Not "no-referrer": browsers would then post "Origin: null".
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


def message(
    request: Request,
    title: str,
    text: str,
    status_code: int = 200,
    action: tuple[str, str] | None = ("/panel", "Ir al panel"),
    sign_out: bool = False,
) -> HTMLResponse:
    """A short page: `action` is its button, `sign_out` adds a form that ends the open session."""
    return page(
        request,
        "message.html",
        status_code,
        title=title,
        text=text,
        action=action,
        sign_out=sign_out,
    )
