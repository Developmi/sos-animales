"""The site has no 'OFICIAL' badge next to the logo and no 'Proyecto Soberano' line."""

from pathlib import Path

import pytest
from httpx import AsyncClient

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = (
    "Proyecto Soberano",
    ">OFICIAL<",
    "OFICIAL VERIFICADA",
    "Oficial Verificad",
)


def test_no_template_or_code_carries_the_removed_badges() -> None:
    offenders = [
        f"{path.relative_to(ROOT)}: {text}"
        for path in (ROOT / "app").rglob("*")
        if path.suffix in {".html", ".txt", ".py", ".json"}
        for text in FORBIDDEN
        if text in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.asyncio
async def test_the_rendered_pages_do_not_show_them(panel_client: AsyncClient) -> None:
    html = (await panel_client.get("/")).text
    assert "Proyecto Soberano" not in html
    assert "OFICIAL" not in html
