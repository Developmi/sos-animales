"""Template environments share the same filters."""

from fastapi.templating import Jinja2Templates

from app.shared.places import place_name


def site_templates(directory: str | list[str]) -> Jinja2Templates:
    templates = Jinja2Templates(directory=directory)
    templates.env.filters["place"] = place_name
    return templates
