"""Turn exceptions into messages that are safe to show to the public."""

from pydantic import ValidationError


def public_message(error: Exception, fallback: str) -> str:
    """Show our own business rule messages; hide everything else.

    ValidationError subclasses ValueError but echoes user input, so it is hidden.
    """
    if isinstance(error, ValueError) and not isinstance(error, ValidationError):
        return str(error)
    return fallback
