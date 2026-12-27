"""Secrets can be delivered as files (one per variable name, e.g. in /run/secrets)."""

import warnings
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings, _existing_dir, settings

PRODUCTION = {
    "APP_ENV": "production",
    "SECRET_KEY": "k" * 40,
    "JWT_SECRET": "j" * 40,
    "BASE_URL": "https://sosanimales.app",
    "FROM_EMAIL": "noreply@sosanimales.app",
    "ADMIN_EMAIL": "admin@example.org",
    "R2_ENDPOINT": "https://r2.invalid",
    "R2_ACCESS_KEY_ID": "id",
    "R2_SECRET_ACCESS_KEY": "secret",
    "R2_BUCKET_NAME": "bucket",
    "R2_PUBLIC_URL": "https://media.example.org",
    "TURNSTILE_SITE_KEY": "0x4real",
    "TURNSTILE_SECRET_KEY": "0x4secret",
    "MEDIA_PUBLIC_ORIGIN": "https://media.sosanimales.app",
}


def _build(secrets: Path, **given: object) -> Settings:
    """Settings where the named variables come from the environment, files or the given values only."""
    values = {k: v for k, v in settings.model_dump().items() if k not in _FILE_NAMES}
    return Settings(_env_file=None, _secrets_dir=secrets, **(values | given))  # type: ignore[call-arg,arg-type]


_FILE_NAMES = {
    "SECRET_KEY",
    "JWT_SECRET",
    "ADMIN_PASSWORD_HASH",
    "DATABASE_URL",
    "VALKEY_URL",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "TURNSTILE_SECRET_KEY",
    "RESEND_API_KEY",
}


@pytest.fixture(autouse=True)
def _no_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _FILE_NAMES:
        monkeypatch.delenv(name, raising=False)


def _write(directory: Path, **files: str) -> None:
    for name, content in files.items():
        (directory / name).write_text(content)


def _all_secrets(directory: Path, **override: str) -> None:
    current = settings.model_dump()
    files = {n: str(current[n] or "") for n in _FILE_NAMES if current[n] is not None}
    _write(directory, **(files | override))


def test_a_required_variable_is_loaded_from_its_file(tmp_path: Path) -> None:
    _all_secrets(tmp_path, DATABASE_URL="postgresql+asyncpg://u:pw@db/app")
    assert _build(tmp_path).DATABASE_URL == "postgresql+asyncpg://u:pw@db/app"


def test_the_trailing_newline_of_a_file_is_dropped(tmp_path: Path) -> None:
    _all_secrets(tmp_path, VALKEY_URL="redis://:pw@valkey:6379/0\n")
    assert _build(tmp_path).VALKEY_URL == "redis://:pw@valkey:6379/0"


def test_the_environment_wins_over_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _all_secrets(tmp_path, DATABASE_URL="from-file")
    monkeypatch.setenv("DATABASE_URL", "from-env")
    assert _build(tmp_path).DATABASE_URL == "from-env"


def test_production_still_rejects_a_weak_secret_from_a_file(tmp_path: Path) -> None:
    _all_secrets(tmp_path, SECRET_KEY="short", JWT_SECRET="j" * 40)
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        _build(tmp_path, **{k: v for k, v in PRODUCTION.items() if k != "SECRET_KEY"})


def test_a_missing_file_is_reported_as_missing(tmp_path: Path) -> None:
    (tmp_path / "x").write_text("")
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        _build(tmp_path)


def test_the_secrets_directory_is_used_only_when_it_exists(tmp_path: Path) -> None:
    assert _existing_dir(tmp_path) == str(tmp_path)
    assert _existing_dir(tmp_path / "missing") is None
    assert Settings.model_config["secrets_dir"] == _existing_dir("/run/secrets")


def test_without_a_secrets_directory_there_are_no_warnings() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Settings(_env_file=None, **settings.model_dump())  # type: ignore[call-arg]


def test_migrations_and_entrypoint_use_the_settings_object() -> None:
    root = Path(__file__).resolve().parent.parent
    env_py = (root / "migrations" / "env.py").read_text()
    assert "settings.DATABASE_URL" in env_py
    assert "os.environ" not in env_py and "getenv" not in env_py
    assert "DATABASE_URL" not in (root / "scripts" / "entrypoint.sh").read_text()
