"""Personal data a visitor may have typed in a comment, found with plain patterns.

A warning for the administrator, never a decision: the comment still needs a person's approval.
"""

import re
from dataclasses import dataclass

from markupsafe import Markup, escape

# Order matters: the first pattern that covers a stretch of text names it
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("enlace", re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)),
    ("correo", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    # Colombian mobile: 3xx xxx xxxx, with or without +57 and separators
    (
        "teléfono",
        re.compile(r"(?<!\d)(?:\+?57[\s.-]?)?3\d{2}[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"),
    ),
    # Landline with area code: (60x) xxx xxxx or 60x xxx xxxx
    ("teléfono", re.compile(r"(?<!\d)\(?60\d\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")),
    # Cédula: 6-10 digits, alone or in thousands groups, usually after the word
    (
        "documento",
        re.compile(
            r"(?:c\.?\s?c\.?|c[eé]dula|nit|documento)[\s.:#-]*\d[\d.\s]{5,12}\d",
            re.IGNORECASE,
        ),
    ),
    ("documento", re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{3}){2}(?![\d.])")),
)


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int
    text: str


def find_personal_data(text: str) -> list[Finding]:
    """Non-overlapping findings, in reading order."""
    found: list[Finding] = []
    taken: list[tuple[int, int]] = []
    for kind, pattern in PATTERNS:
        for match in pattern.finditer(text):
            span = match.span()
            if any(span[0] < end and start < span[1] for start, end in taken):
                continue
            taken.append(span)
            found.append(Finding(kind, span[0], span[1], match.group()))
    return sorted(found, key=lambda f: f.start)


def highlight(text: str) -> Markup:
    """The text escaped, with each finding wrapped in <mark>."""
    out = Markup("")
    cursor = 0
    for finding in find_personal_data(text):
        out += escape(text[cursor : finding.start])
        out += Markup('<mark title="{}">{}</mark>').format(finding.kind, finding.text)
        cursor = finding.end
    return out + escape(text[cursor:])


def kinds(text: str) -> list[str]:
    return sorted({f.kind for f in find_personal_data(text)})
