"""Migrations and seed can be switched off, so production runs them on their own."""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({}, ["alembic upgrade head", "python -m seed", "started"]),
        ({"RUN_MIGRATIONS": "false"}, ["python -m seed", "started"]),
        ({"RUN_SEED": "false"}, ["alembic upgrade head", "started"]),
        ({"RUN_MIGRATIONS": "false", "RUN_SEED": "false"}, ["started"]),
        ({"RUN_MIGRATIONS": "False", "RUN_SEED": "0"}, ["started"]),
        ({"RUN_MIGRATIONS": "NO", "RUN_SEED": "off"}, ["started"]),
        (
            {"RUN_MIGRATIONS": "True", "RUN_SEED": "1"},
            ["alembic upgrade head", "python -m seed", "started"],
        ),
        (
            {"RUN_MIGRATIONS": "yes", "RUN_SEED": ""},
            ["alembic upgrade head", "python -m seed", "started"],
        ),
    ],
)
def test_entrypoint_flags(
    tmp_path: Path, flags: dict[str, str], expected: list[str]
) -> None:
    calls = tmp_path / "calls"
    for name in ("alembic", "python"):
        stub = tmp_path / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> {calls}\n')
        stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}"} | flags
    subprocess.run(
        ["sh", "scripts/entrypoint.sh", "sh", "-c", f"echo started >> {calls}"],
        env=env,
        check=True,
        capture_output=True,
    )
    assert calls.read_text().splitlines() == expected
