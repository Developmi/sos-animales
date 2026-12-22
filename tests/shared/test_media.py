"""B5: photo pipeline. Content is validated, metadata dropped and size bounded."""

import asyncio
import io
import threading
from pathlib import Path

import pytest
from fastapi import UploadFile
from PIL import Image, ImageCms
from pydantic import ValidationError

from app.config import Settings, settings
from app.shared.media import process_image, store_images


def upload(data: bytes, name: str = "foto.jpg") -> UploadFile:
    return UploadFile(filename=name, file=io.BytesIO(data))


def _upload(image: Image.Image, fmt: str, **params: object) -> UploadFile:
    buffer = io.BytesIO()
    image.save(buffer, fmt, **params)
    return upload(buffer.getvalue())


def encode(image: Image.Image, fmt: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, fmt, **options)
    return buffer.getvalue()


def decode(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


async def test_exif_and_gps_are_removed_and_orientation_applied() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees
    exif[0x010F] = "CameraMaker"
    exif.get_ifd(0x8825)[1] = "N"
    exif.get_ifd(0x8825)[2] = (4.0, 36.0, 0.0)
    data = encode(Image.new("RGB", (40, 20), "red"), "JPEG", exif=exif)

    result = await process_image(upload(data))

    for output in (result.full, result.thumb):
        image = decode(output)
        assert image.format == "WEBP"
        assert dict(image.getexif()) == {}
        assert not {"exif", "xmp", "icc_profile"} & set(image.info)
        assert b"CameraMaker" not in output
    assert decode(result.full).size == (20, 40)


async def test_large_photo_is_resized_and_thumbnailed() -> None:
    data = encode(Image.new("RGB", (8000, 6000), "blue"), "JPEG")
    result = await process_image(upload(data))
    assert max(decode(result.full).size) == 1600
    assert max(decode(result.thumb).size) == 480


async def test_png_transparency_is_kept() -> None:
    data = encode(Image.new("RGBA", (30, 30), (0, 255, 0, 0)), "PNG")
    result = await process_image(upload(data, "foto.png"))
    pixel = decode(result.full).convert("RGBA").getpixel((5, 5))
    assert isinstance(pixel, tuple)
    assert pixel[3] == 0


@pytest.mark.parametrize(
    "data",
    [
        b"<html><script>alert(1)</script></html>",
        b"",
        encode(Image.new("RGB", (10, 10)), "GIF"),
        encode(Image.new("RGB", (200, 200)), "JPEG")[:100],
        encode(Image.new("1", (9000, 6000)), "PNG"),
        encode(
            Image.new("RGB", (10, 10), "red"),
            "PNG",
            save_all=True,
            append_images=[Image.new("RGB", (10, 10), "blue")],
        ),
    ],
    ids=["html", "empty", "gif", "truncated", "too-many-pixels", "animated"],
)
async def test_rejects_anything_but_a_bounded_still_photo(data: bytes) -> None:
    with pytest.raises(ValueError):
        await process_image(upload(data))


async def test_rejects_files_over_five_megabytes() -> None:
    with pytest.raises(ValueError, match="5 MB"):
        await process_image(upload(b"0" * (5 * 1024 * 1024 + 1)))


async def test_local_storage_uses_random_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "R2_ENDPOINT", None)
    monkeypatch.setattr(settings, "MEDIA_LOCAL_DIR", str(tmp_path))
    data = encode(Image.new("RGB", (10, 10)), "JPEG")
    image = await process_image(upload(data, "../../evil name.php"))

    [(url, thumb_url)] = await store_images([image])

    assert url.startswith("/media/") and url.endswith(".webp")
    assert thumb_url == url.replace(".webp", "_thumb.webp")
    assert "evil" not in url
    assert (tmp_path / url.removeprefix("/media/")).read_bytes() == image.full


async def test_r2_storage_sets_content_type_and_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    class FakeS3:
        def put_object(self, **kwargs: object) -> None:
            calls.append(kwargs)

    monkeypatch.setattr(settings, "R2_ENDPOINT", "https://r2.invalid")
    monkeypatch.setattr(settings, "R2_BUCKET_NAME", "bucket")
    monkeypatch.setattr(settings, "R2_PUBLIC_URL", "https://media.example.org/")
    monkeypatch.setattr("boto3.client", lambda *args, **kwargs: FakeS3())
    image = await process_image(upload(encode(Image.new("RGB", (10, 10)), "JPEG")))

    [(url, thumb_url)] = await store_images([image])

    assert url.startswith("https://media.example.org/") and "org//" not in url
    assert [c["Key"] for c in calls] == [
        url.rsplit("/", 1)[1],
        thumb_url.rsplit("/", 1)[1],
    ]
    for call in calls:
        assert call["ContentType"] == "image/webp"
        assert call["CacheControl"] == "public, max-age=31536000, immutable"


PRODUCTION = {
    "APP_ENV": "production",
    "SECRET_KEY": "k" * 40,
    "JWT_SECRET": "j" * 40,
    "BASE_URL": "https://sosanimales.developmi.com",
    "FROM_EMAIL": "noreply@sosanimales.developmi.com",
    "ADMIN_EMAIL": "admin@example.org",
    "R2_ENDPOINT": "https://r2.invalid",
    "R2_ACCESS_KEY_ID": "id",
    "R2_SECRET_ACCESS_KEY": "secret",
    "R2_BUCKET_NAME": "bucket",
    "R2_PUBLIC_URL": "https://media.example.org",
    "TURNSTILE_SITE_KEY": "0x4real",
    "TURNSTILE_SECRET_KEY": "0x4secret",
    "MEDIA_PUBLIC_ORIGIN": "https://media-sosanimales.developmi.com",
}


def test_production_accepts_the_launch_subdomain() -> None:
    cfg = Settings.model_validate(settings.model_dump() | PRODUCTION)
    assert cfg.BASE_URL == "https://sosanimales.developmi.com"
    assert cfg.FROM_EMAIL == "noreply@sosanimales.developmi.com"


@pytest.mark.parametrize("missing", [k for k in PRODUCTION if k != "APP_ENV"])
def test_production_refuses_to_start_without_media_settings(missing: str) -> None:
    values = settings.model_dump() | PRODUCTION | {missing: ""}
    with pytest.raises(ValidationError, match=missing):
        Settings.model_validate(values)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FROM_EMAIL", "noreply@example.org"),
        ("FROM_EMAIL", "noreply@localhost"),
        ("BASE_URL", "https://localhost"),
        ("BASE_URL", "https://app.example.com"),
    ],
)
def test_production_refuses_placeholder_hosts(name: str, value: str) -> None:
    values = settings.model_dump() | PRODUCTION | {name: value}
    with pytest.raises(ValidationError, match=name):
        Settings.model_validate(values)


def test_no_default_sender_or_nominatim_contact_domain_of_the_old_project() -> None:
    defaults = Settings.model_fields
    assert defaults["FROM_EMAIL"].default == ""
    assert defaults["NOMINATIM_CONTACT"].default == "info@developmi.com"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SECRET_KEY", "short"),
        ("JWT_SECRET", "x" * 31),
        ("SECRET_KEY", "change-me-to-a-secure-random-secret-key-at-least-32-chars"),
        ("JWT_SECRET", "replace-with-a-random-secret-key-at-least-32-chars"),
    ],
)
def test_production_refuses_weak_or_example_signing_keys(name: str, value: str) -> None:
    values = settings.model_dump() | PRODUCTION | {name: value}
    with pytest.raises(ValidationError, match=name):
        Settings.model_validate(values)


def test_production_refuses_the_same_value_for_both_signing_keys() -> None:
    values = settings.model_dump() | PRODUCTION | {"JWT_SECRET": "k" * 40}
    with pytest.raises(ValidationError, match="distinct"):
        Settings.model_validate(values)


def test_production_starts_with_every_media_setting() -> None:
    assert (
        Settings.model_validate(settings.model_dump() | PRODUCTION).APP_ENV
        == "production"
    )


def test_settings_requires_app_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APP_ENV", raising=False)
    values = settings.model_dump()
    values.pop("APP_ENV", None)
    with pytest.raises(ValidationError, match="APP_ENV"):
        Settings.model_validate(values)


async def test_multi_picture_jpeg_from_phones_is_accepted() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(
        buffer,
        "MPO",
        save_all=True,
        append_images=[Image.new("RGB", (32, 32), "blue")],
    )

    result = await process_image(
        UploadFile(file=io.BytesIO(buffer.getvalue()), filename="phone.jpg")
    )

    assert Image.open(io.BytesIO(result.full)).format == "WEBP"


async def test_large_png_is_rejected_to_bound_memory() -> None:
    upload = _upload(Image.new("RGBA", (3500, 2500)), "PNG")

    with pytest.raises(ValueError, match="megapíxeles"):
        await process_image(upload)


async def test_16_bit_grayscale_keeps_its_tones() -> None:
    upload = _upload(Image.new("I;16", (32, 32), 30000), "PNG")

    result = await process_image(upload)

    pixel = Image.open(io.BytesIO(result.full)).convert("L").getpixel((0, 0))
    assert isinstance(pixel, int)
    assert 110 <= pixel <= 125


async def test_keyed_transparency_survives_a_color_profile() -> None:
    image = Image.new("RGB", (32, 32), (1, 2, 3))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    upload = _upload(image, "PNG", transparency=(1, 2, 3), icc_profile=profile)

    result = await process_image(upload)

    output = Image.open(io.BytesIO(result.full)).convert("RGBA")
    assert output.getchannel("A").getextrema() == (0, 0)


async def test_server_faults_are_not_reported_as_a_bad_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def exhausted(*_: object) -> None:
        raise MemoryError

    monkeypatch.setattr("app.shared.media._process", exhausted)

    with pytest.raises(MemoryError):
        await process_image(upload(b"irrelevant"))


async def test_a_cancelled_request_does_not_free_the_decode_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    running: list[int] = []
    overlap: list[int] = []

    def slow(_: bytes, square: int | None) -> None:
        running.append(1)
        overlap.append(len(running))
        release.wait(2)
        running.pop()

    monkeypatch.setattr("app.shared.media._process", slow)
    first = asyncio.create_task(process_image(upload(b"a")))
    await asyncio.sleep(0.05)
    first.cancel()
    second = asyncio.create_task(process_image(upload(b"b")))
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.gather(first, second, return_exceptions=True)

    assert max(overlap) == 1
