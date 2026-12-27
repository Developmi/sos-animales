"""Template environments share the same filters."""

from fastapi.templating import Jinja2Templates

from app.shared import field_rules, uploads
from app.shared.places import place_name


def site_templates(directory: str | list[str]) -> Jinja2Templates:
    templates = Jinja2Templates(directory=directory)
    templates.env.filters["place"] = place_name
    templates.env.globals.update(uploads.template_globals())
    templates.env.globals.update(field_rules.template_globals())
    return templates
