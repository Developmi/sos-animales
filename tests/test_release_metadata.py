"""The version is declared in three places; they must move together at every release."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    return str(
        tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    )


def test_the_image_label_follows_the_project_version() -> None:
    label = re.search(
        r'org\.opencontainers\.image\.version="([^"]+)"',
        (ROOT / "Dockerfile").read_text(),
    )
    assert label is not None
    assert label.group(1) == _pyproject_version()


def test_the_api_version_follows_the_project_version() -> None:
    from app.main import app

    assert app.version == _pyproject_version()
