"""Form controls must be at least 16px or iOS Safari zooms the page on focus."""

import re
from pathlib import Path

CSS = (
    Path(__file__).resolve().parent.parent / "app/static/css/sos-animales.css"
).read_text(encoding="utf-8")


def _font_size(selector: str) -> int:
    block = re.search(rf"^{re.escape(selector)}\s*\{{(.*?)\n\}}", CSS, re.S | re.M)
    assert block, selector
    return int(re.search(r"font-size:\s*(\d+)px", block.group(1)).group(1))  # type: ignore[union-attr]


def test_form_control_is_at_least_16px() -> None:
    assert _font_size(".form-control") >= 16


def test_search_select_is_at_least_16px() -> None:
    assert _font_size(".search-select") >= 16


def test_bare_selects_and_textareas_have_a_16px_floor() -> None:
    assert re.search(r"^select,\s*\ntextarea,.*?font-size:\s*16px", CSS, re.S | re.M)
