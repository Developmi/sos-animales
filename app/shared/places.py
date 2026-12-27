"""Display names of municipalities and departments, whatever case or spacing they were stored in."""

import re

# Connectors stay lowercase unless they start the name ("La Guajira", "Norte de Santander").
CONNECTORS = {"de", "del", "la", "las", "los", "el", "y", "e", "o", "u"}
DISTRICT = re.compile(r"^d\.?c\.*(?P<tail>[,;]?)$", re.IGNORECASE)


def _word(word: str, first: bool) -> str:
    district = DISTRICT.match(word)
    if district:
        return f"D.C.{district['tail']}"
    bare = word.rstrip(",;")
    if not first and bare.lower() in CONNECTORS:
        return word.lower()
    return "-".join(part[:1].upper() + part[1:].lower() for part in word.split("-"))


def place_name(raw: str | None) -> str:
    """`bogotá d.c..` -> `Bogotá D.C.`, `valle  del cauca` -> `Valle del Cauca`."""
    words = (raw or "").split()
    return " ".join(_word(word, index == 0) for index, word in enumerate(words))
