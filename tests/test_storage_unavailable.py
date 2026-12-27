"""A photo store that does not answer must give a clear 503, never a generic 500."""

import logging

import pytest
from fastapi import HTTPException

from app.config import settings
from app.shared import media


def _down(files: list[tuple[str, bytes]]) -> str:
    raise ConnectionError("endpoint unreachable: secret-host.internal")


@pytest.mark.asyncio
async def test_a_failing_store_is_a_503_with_a_spanish_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings, "R2_ENDPOINT", "http://s3.invalid")
    monkeypatch.setattr(media, "_store_r2", _down)
    with caplog.at_level(logging.ERROR), pytest.raises(HTTPException) as caught:
        await media.store_images([media.ProcessedImage(full=b"x", thumb=b"y")])
    assert caught.value.status_code == 503
    assert "fotos" in caught.value.detail and "de nuevo" in caught.value.detail
    assert "secret-host" not in caught.value.detail
    assert "secret-host" in caplog.text  # the operator still sees the cause
