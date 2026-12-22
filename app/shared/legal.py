"""Single source for the version and effective date of the legal texts.

Edit both values here on launch day; every legal template renders them.
"""

from datetime import date

LEGAL_VERSION = "1.4.1"
LEGAL_EFFECTIVE_DATE = date(2026, 12, 31)

_MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def effective_date_es(value: date = LEGAL_EFFECTIVE_DATE) -> str:
    """Format a date in Spanish, e.g. '31 de diciembre de 2026'."""
    return f"{value.day} de {_MONTHS[value.month - 1]} de {value.year}"
