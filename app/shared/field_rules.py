"""The rules of the form fields, read from the validators so the hints can never drift from them."""

import re
from typing import Any

from pydantic import BaseModel

from app.domains.animals.schemas import AnimalCreate
from app.domains.sterilization.schemas import CampaignCreate

MAX_DESCRIPTION = 1000
ADDRESS_MIN, ADDRESS_MAX = 5, 500
WHATSAPP = re.compile(r"\+?[0-9][0-9 -]{6,19}")
WHATSAPP_EXAMPLE = "300 123 4567"


def _bounds(model: type[BaseModel], field: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for item in model.model_fields[field].metadata:
        for key, name in (
            ("min_length", "min"),
            ("max_length", "max"),
            ("ge", "min"),
            ("le", "max"),
        ):
            if hasattr(item, key):
                found[name] = getattr(item, key)
    return found


def template_globals() -> dict[str, Any]:
    return {
        "rules": {
            "animal_name": _bounds(AnimalCreate, "name"),
            "breed": _bounds(AnimalCreate, "breed"),
            "age_months": _bounds(AnimalCreate, "age_months"),
            "microchip": _bounds(AnimalCreate, "microchip"),
            "campaign_title": _bounds(CampaignCreate, "title"),
            "capacity": _bounds(CampaignCreate, "capacity"),
            "address": {"min": ADDRESS_MIN, "max": ADDRESS_MAX},
            "description": {"max": MAX_DESCRIPTION},
            "whatsapp_example": WHATSAPP_EXAMPLE,
        }
    }
