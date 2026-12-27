"""Image upload limits in one place: the forms print them, the browser checks them, the server enforces them."""

import json

from app.shared import media

MAX_FILE_BYTES = media.MAX_INPUT_BYTES
MAX_FILE_MB = MAX_FILE_BYTES // (1024 * 1024)
MAX_PHOTOS = 5
MAX_PIXELS = media.MAX_PIXELS
MAX_PNG_WEBP_PIXELS = media.MAX_FULL_DECODE_PIXELS
STORED_SIDE = media.FULL_SIDE
LOGO_SIDE = media.LOGO_SIDE
TYPES = ("image/jpeg", "image/png", "image/webp")
ACCEPT = ",".join(TYPES)
FORMATS_LABEL = "JPG, PNG o WebP"
# Recommendation, not a rule: the site shows photos up to STORED_SIDE px wide.
RECOMMENDED_WIDTH = 1200
RECOMMENDED_HEIGHT = 900
# Below this width a photo looks blurry on the site: the script warns, it does not block.
MIN_WIDTH = 600


def browser_config() -> str:
    """The limits as JSON for the upload script (`data-upload-config`)."""
    return json.dumps(
        {
            "maxBytes": MAX_FILE_BYTES,
            "maxFiles": MAX_PHOTOS,
            "types": list(TYPES),
            "maxPixelsJpeg": MAX_PIXELS,
            "maxPixelsOther": MAX_PNG_WEBP_PIXELS,
            "minWidth": MIN_WIDTH,
        }
    )


def template_globals() -> dict[str, object]:
    return {
        "upload": {
            "max_mb": MAX_FILE_MB,
            "max_photos": MAX_PHOTOS,
            "accept": ACCEPT,
            "formats": FORMATS_LABEL,
            "width": RECOMMENDED_WIDTH,
            "height": RECOMMENDED_HEIGHT,
            "logo_side": LOGO_SIDE,
            "config": browser_config(),
        }
    }
