"""Photo pipeline: validate by content, strip metadata, resize and store."""

import asyncio
import io
import logging
import threading
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageCms, ImageOps

from app.config import settings

logger = logging.getLogger(__name__)

MAX_INPUT_BYTES = 5 * 1024 * 1024
# Covers 48 MP phone cameras, which JPEG draft mode decodes at reduced size.
MAX_PIXELS = 50_000_000
# PNG and WebP decode at full size, so they get a limit the container can hold.
MAX_FULL_DECODE_PIXELS = 8_500_000  # a 4K screenshot fits
FULL_SIDE = 1600
THUMB_SIDE = 480
LOGO_SIDE = 512
# The JPEG opener also yields MPO, the multi-picture JPEG many phones produce.
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
CACHE_CONTROL = "public, max-age=31536000, immutable"

Image.MAX_IMAGE_PIXELS = 40_000_000
# One decode at a time, so concurrent uploads cannot exhaust the container memory
# It is held by the worker thread, which keeps running if the request is cancelled.
_DECODE_SLOT = threading.Lock()


@dataclass(frozen=True)
class ProcessedImage:
    full: bytes
    thumb: bytes


def _to_srgb(image: Image.Image, mode: str) -> Image.Image:
    """Convert to sRGB so that dropping the color profile keeps the colors."""
    profile = image.info.get("icc_profile")
    alpha = None
    if mode == "RGBA":
        # The profile transform drops alpha, so it is set aside and restored
        rgba = image.convert("RGBA")
        alpha, image = rgba.getchannel("A"), rgba.convert("RGB")
    if profile:
        try:
            converted = ImageCms.profileToProfile(
                image,
                ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            )
            if converted is not None:
                image = converted
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass  # unusable profile: fall back to a plain conversion
    image = image.convert("RGB")
    if alpha is not None:
        image.putalpha(alpha)
    return image


def _encode(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=80)
    return buffer.getvalue()


def _process_one_at_a_time(data: bytes, square: int | None) -> ProcessedImage:
    with _DECODE_SLOT:
        return _process(data, square)


def _process(data: bytes, square: int | None) -> ProcessedImage:
    with warnings.catch_warnings():
        # The pixel limit is enforced below, with room for 48 MP cameras
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS) as probe:
            is_jpeg = probe.format in ("JPEG", "MPO")
            limit = MAX_PIXELS if is_jpeg else MAX_FULL_DECODE_PIXELS
            if probe.width * probe.height > limit:
                raise ValueError("too many pixels")
            if probe.format != "MPO" and getattr(probe, "is_animated", False):
                raise ValueError("animated")
            probe.verify()
        # verify() leaves the image unusable, so it is opened again
        with Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS) as source:
            source.draft("RGB", (FULL_SIDE, FULL_SIDE))  # cheaper JPEG decode
            source.load()
            upright = ImageOps.exif_transpose(source)
            mode = "RGBA" if upright.has_transparency_data else "RGB"
            if upright.mode.startswith("I"):
                # 16-bit grayscale would otherwise clip to white
                upright = upright.point(lambda value: value * (1 / 256)).convert("L")
            elif upright.mode in ("P", "LA", "PA"):
                upright = upright.convert(mode)
            clean = _to_srgb(upright, mode)

    clean.info.clear()  # EXIF, GPS, XMP and ICC never reach the output
    if square:
        clean = ImageOps.fit(clean, (square, square))  # centered crop
    else:
        clean.thumbnail((FULL_SIDE, FULL_SIDE))
    full = _encode(clean)
    clean.thumbnail((THUMB_SIDE, THUMB_SIDE))
    return ProcessedImage(full=full, thumb=_encode(clean))


async def process_image(
    upload: UploadFile, square: int | None = None
) -> ProcessedImage:
    """Return the clean WebP versions of an upload, or raise ValueError."""
    await upload.seek(0)
    data = await upload.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("Cada foto debe pesar 5 MB o menos.")
    try:
        return await asyncio.to_thread(_process_one_at_a_time, data, square)
    except MemoryError:
        raise  # a server fault, not a bad file
    except Exception as error:
        # Pillow raises many types for hostile files; none is worth showing
        raise ValueError(
            "Solo se aceptan fotos JPG, PNG o WebP sin animación, de hasta 50 megapíxeles (8 en PNG y WebP)."
        ) from error


def _store_local(files: list[tuple[str, bytes]]) -> str:
    directory = Path(settings.MEDIA_LOCAL_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in files:
        (directory / name).write_bytes(data)
    return "/media"


def _store_r2(files: list[tuple[str, bytes]]) -> str:
    import boto3
    from botocore.config import Config as BotoConfig

    client: Any = boto3.client(
        "s3",
        endpoint_url=settings.R2_ENDPOINT,
        aws_access_key_id=settings.R2_ACCESS_KEY_ID,
        aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
        config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    )
    for name, data in files:
        client.put_object(
            Bucket=settings.R2_BUCKET_NAME,
            Key=name,
            Body=data,
            ContentType="image/webp",
            CacheControl=CACHE_CONTROL,
        )
    return str(settings.R2_PUBLIC_URL).rstrip("/")


async def _store(files: list[tuple[str, bytes]]) -> str:
    """Write the files and return the public base URL."""
    store = _store_r2 if settings.R2_ENDPOINT else _store_local
    try:
        return await asyncio.to_thread(store, files)
    except Exception as error:
        logger.error("Photo storage is unavailable", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="No fue posible guardar las fotos en este momento. Inténtalo de nuevo en unos minutos; lo que escribiste sigue en el formulario.",
        ) from error


async def store_logo(upload: UploadFile) -> str:
    """Store a square version of an organization logo and return its URL."""
    image = await process_image(upload, square=LOGO_SIDE)
    name = f"{uuid.uuid4().hex}.webp"
    return f"{await _store([(name, image.full)])}/{name}"


async def store_images(images: list[ProcessedImage]) -> list[tuple[str, str]]:
    """Store each image and its thumbnail; return their public URLs in order."""
    names = [uuid.uuid4().hex for _ in images]
    files = [
        item
        for name, image in zip(names, images, strict=True)
        for item in (
            (f"{name}.webp", image.full),
            (f"{name}_thumb.webp", image.thumb),
        )
    ]
    base = await _store(files)
    return [(f"{base}/{n}.webp", f"{base}/{n}_thumb.webp") for n in names]
