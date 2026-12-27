"""Hints and validation of image uploads come from the limits the server really applies."""

import json
import re
from pathlib import Path
from typing import Any

from app.shared import media, uploads
from app.shared.templating import site_templates

CADDYFILE = Path("proxy/Caddyfile").read_text()


def test_limits_are_the_ones_media_enforces() -> None:
    assert uploads.MAX_FILE_BYTES == media.MAX_INPUT_BYTES
    assert uploads.MAX_PIXELS == media.MAX_PIXELS
    assert uploads.MAX_PNG_WEBP_PIXELS == media.MAX_FULL_DECODE_PIXELS
    assert uploads.STORED_SIDE == media.FULL_SIDE
    assert uploads.LOGO_SIDE == media.LOGO_SIDE


def test_a_full_set_of_photos_fits_the_proxy_request_limit() -> None:
    limits = re.findall(r"max_size\s+(\d+)MiB", CADDYFILE)
    assert limits, "no request_body limits found in the proxy configuration"
    largest = max(int(limit) for limit in limits)
    assert uploads.MAX_PHOTOS * uploads.MAX_FILE_BYTES <= largest * 1024 * 1024


def test_the_guide_macro_prints_the_real_numbers() -> None:
    templates = site_templates("app/shared/templates")
    macro: Any = templates.env.get_template("macros/upload.html").module
    html = str(macro.photo_guide("fotos", multiple=True))
    assert f"{uploads.MAX_FILE_MB} MB" in html
    assert f"{uploads.MAX_PHOTOS} fotos" in html
    assert "JPG, PNG o WebP" in html
    assert f"{uploads.RECOMMENDED_WIDTH}" in html
    assert 'id="fotos-guide"' in html


def test_the_browser_gets_the_same_limits_as_json() -> None:
    config = json.loads(uploads.browser_config())
    assert config["maxBytes"] == uploads.MAX_FILE_BYTES
    assert config["maxFiles"] == uploads.MAX_PHOTOS
    assert set(config["types"]) == {"image/jpeg", "image/png", "image/webp"}
