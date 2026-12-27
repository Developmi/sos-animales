"""Template environments share the same filters."""

from datetime import datetime

from fastapi.templating import Jinja2Templates

from app.shared import field_rules, uploads
from app.shared.clock import BOGOTA
from app.shared.places import place_name


def co_date(value: datetime | None) -> str:
    """A moment as a Colombian date and time, e.g. 27/12/2026 4:15 p. m."""
    if value is None:
        return ""
    local = value.astimezone(BOGOTA)
    hour = local.hour % 12 or 12
    suffix = "a. m." if local.hour < 12 else "p. m."
    return f"{local:%d/%m/%Y} {hour}:{local:%M} {suffix}"


def site_templates(directory: str | list[str]) -> Jinja2Templates:
    templates = Jinja2Templates(directory=directory)
    templates.env.filters["place"] = place_name
    templates.env.filters["co_date"] = co_date
    templates.env.globals.update(uploads.template_globals())
    templates.env.globals.update(field_rules.template_globals())
    return templates
