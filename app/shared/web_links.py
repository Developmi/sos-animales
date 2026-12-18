"""Links typed by users end up in href attributes, so only web addresses pass."""


def require_web_url(value: str | None) -> str | None:
    if value and not value.lower().startswith(("http://", "https://")):
        raise ValueError("El enlace debe empezar por http:// o https://")
    return value or None
