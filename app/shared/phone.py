"""Colombian phone numbers as WhatsApp expects them."""


def whatsapp_number(raw: str) -> str:
    """Digits only, with the country code added to a local mobile number."""
    digits = "".join(c for c in raw if c in "0123456789")
    if len(digits) == 10 and not digits.startswith("57"):
        return f"57{digits}"
    return digits
