"""Development /media: missing directory is a 404 and webp has the right MIME type."""

import os
import subprocess
import sys
from pathlib import Path

PROBE = """
import mimetypes
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
print(client.get("/media/none.webp").status_code)
print(client.get("/media/photo.webp").headers.get("content-type"))
print(mimetypes.guess_type("x.webp")[0])
"""


def _run(media_dir: Path) -> list[str]:
    env = {
        **os.environ,
        "APP_ENV": "development",
        "MEDIA_LOCAL_DIR": str(media_dir),
    }
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", PROBE],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.splitlines()


def test_missing_media_dir_is_created_and_answers_404(tmp_path: Path) -> None:
    media = tmp_path / "does-not-exist-yet"
    status, _, _ = _run(media)
    assert status == "404"
    assert media.is_dir()


def test_webp_is_served_as_image_webp(tmp_path: Path) -> None:
    (tmp_path / "photo.webp").write_bytes(b"RIFF0000WEBP")
    _, served, guessed = _run(tmp_path)
    assert served == "image/webp"
    assert guessed == "image/webp"


def test_unwritable_media_dir_does_not_crash(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    status, _, _ = _run(blocker / "media")
    assert status == "404"
