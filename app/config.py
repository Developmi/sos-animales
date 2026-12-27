"""Configuration via pydantic-settings from environment variables.

Exposed settings:
- DATABASE_URL (str): async PostgreSQL connection URL
- SECRET_KEY (str): internal signing key
- PLAUSIBLE_DOMAIN / PLAUSIBLE_URL (str | None): privacy-friendly analytics opt-in
- COMMUNITY_VOTE_THRESHOLD (int): minimum consensus votes for community state overrides
- VALKEY_URL (str): connection URL for Valkey (Redis-compatible) cache
- SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASSWORD / FROM_EMAIL: transactional email dispatch
- APP_ENV / MEDIA_LOCAL_DIR / MEDIA_PUBLIC_ORIGIN / R2_*: photo storage
"""

import ipaddress
from pathlib import Path
from typing import Literal, Self

from pydantic import ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The signing keys printed in .env.example; copying them to production must not start the app
_EXAMPLE_SECRETS = frozenset(
    {
        "change-me-to-a-secure-random-secret-key-at-least-32-chars",
        "replace-with-a-random-secret-key-at-least-32-chars",
    }
)
_MIN_SECRET_LENGTH = 32
_PLACEHOLDER_HOSTS = (
    "localhost",
    "127.0.0.1",
    "example.com",
    "example.org",
    "example.net",
)


def _existing_dir(path: str | Path) -> str | None:
    """The directory as a string when it exists, else None (no warning from pydantic-settings)."""
    return str(path) if Path(path).is_dir() else None


def _is_placeholder_host(host: str) -> bool:
    """True for hosts that cannot be a real public address (local or reserved for examples)."""
    name = host.split("/", 1)[0].split(":", 1)[0].lower()
    return not name or any(
        name == p or name.endswith("." + p) for p in _PLACEHOLDER_HOSTS
    )


class Settings(BaseSettings):
    DATABASE_URL: str
    SECRET_KEY: str
    COMMUNITY_VOTE_THRESHOLD: int
    VALKEY_URL: str

    # Comma-separated trusted reverse proxy IPs or CIDR networks (Caddy, Tailscale CGNAT, Docker bridge)
    TRUSTED_PROXY_IPS: str = "127.0.0.1,::1,100.64.0.0/10,172.16.0.0/12"

    # Plausible Analytics (optional - loaded only with explicit user consent)
    PLAUSIBLE_DOMAIN: str | None = None
    PLAUSIBLE_URL: str | None = None

    # Transactional email configuration (adapter pattern)
    EMAIL_PROVIDER: str = "smtp"
    RESEND_API_KEY: str | None = None
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    # Sender address; required in production, there is no default domain
    FROM_EMAIL: str = ""
    # Name shown next to the sender address, and where replies go (the general address, never a person)
    FROM_NAME: str = "SOS Animales"
    REPLY_TO_EMAIL: str = "info@sosanimales.app"
    # Contact shown to OpenStreetMap Nominatim in the User-Agent (its usage policy asks for one)
    NOMINATIM_CONTACT: str = "info@sosanimales.app"

    # Cloudflare Turnstile; the defaults are Cloudflare's always-pass test keys
    TURNSTILE_SITE_KEY: str | None = "1x00000000000000000000AA"
    TURNSTILE_SECRET_KEY: str | None = "1x0000000000000000000000000000000AA"

    # Public address of the site, used in the links sent by email
    BASE_URL: str = "http://localhost:8000"
    # Receives a copy of every notice that needs a person
    ADMIN_EMAIL: str | None = None

    # Required: "production" refuses to start without object storage
    APP_ENV: Literal["development", "production"]
    # Photo directory in development when R2 is not configured
    MEDIA_LOCAL_DIR: str = "var/media"
    MEDIA_PUBLIC_ORIGIN: str | None = None

    # Cloudflare R2 object storage (required in production)
    R2_ENDPOINT: str | None = None
    R2_ACCESS_KEY_ID: str | None = None
    R2_SECRET_ACCESS_KEY: str | None = None
    R2_BUCKET_NAME: str | None = None
    R2_PUBLIC_URL: str | None = None

    # Admin authentication
    ADMIN_PASSWORD_HASH: str
    JWT_SECRET: str
    JWT_EXPIRE_MINUTES: int = 480

    # SQLAlchemy echo mode (True logs all queries)
    DATABASE_ECHO: bool = False

    # Days an animal stays published before its organization must renew it
    ANIMAL_TTL_DAYS: int = 60

    # Port for Prometheus metrics, never published by the proxy; 0 turns it off
    METRICS_PORT: int = 9100

    # Freshness policy (days)
    FRESHNESS_DAYS: int = 5
    FRESHNESS_HIDE_DAYS: int = 15

    @field_validator("ADMIN_PASSWORD_HASH", mode="before")
    @classmethod
    def normalize_admin_password_hash(cls, v: str) -> str:
        if isinstance(v, str):
            v = v.strip().strip("'\"")
            if v.startswith("2b$") or v.startswith("2a$") or v.startswith("2y$"):
                v = "$" + v
        return v

    @field_validator("TRUSTED_PROXY_IPS")
    @classmethod
    def validate_trusted_proxy_ips(cls, v: str) -> str:
        entries = [item.strip() for item in v.split(",") if item.strip()]
        if not entries:
            raise ValueError(
                "TRUSTED_PROXY_IPS must contain at least one IP, CIDR network, or '*'"
            )
        for entry in entries:
            if entry == "*":
                continue
            try:
                if "/" in entry:
                    ipaddress.ip_network(entry, strict=False)
                else:
                    ipaddress.ip_address(entry)
            except ValueError as err:
                raise ValueError(
                    f"Invalid entry '{entry}' in TRUSTED_PROXY_IPS. Use valid IP or CIDR notation (e.g. '100.64.0.0/10'), not glob wildcards."
                ) from err
        return ",".join(entries)

    @field_validator("EMAIL_PROVIDER")
    @classmethod
    def validate_email_provider(cls, v: str) -> str:
        provider = v.strip().lower()
        if provider not in ("smtp", "resend"):
            raise ValueError(
                f"Invalid EMAIL_PROVIDER '{v}'. Supported providers are 'smtp' or 'resend'."
            )
        return provider

    @field_validator("FRESHNESS_HIDE_DAYS")
    @classmethod
    def validate_hide_days_greater_than_freshness(
        cls, v: int, info: ValidationInfo
    ) -> int:
        if v <= info.data.get("FRESHNESS_DAYS", 5):
            raise ValueError("FRESHNESS_HIDE_DAYS must be greater than FRESHNESS_DAYS")
        return v

    @model_validator(mode="after")
    def require_media_storage_in_production(self) -> Self:
        if self.APP_ENV != "production":
            return self
        missing = [
            name
            for name in (
                "R2_ENDPOINT",
                "R2_ACCESS_KEY_ID",
                "R2_SECRET_ACCESS_KEY",
                "R2_BUCKET_NAME",
                "R2_PUBLIC_URL",
                "MEDIA_PUBLIC_ORIGIN",
                "ADMIN_EMAIL",
            )
            if not getattr(self, name)
        ]
        if not self.BASE_URL.startswith("https://") or _is_placeholder_host(
            self.BASE_URL.split("//", 1)[1]
        ):
            missing.append("BASE_URL")
        if not self.FROM_EMAIL or _is_placeholder_host(
            self.FROM_EMAIL.rpartition("@")[2]
        ):
            missing.append("FROM_EMAIL")
        missing += [
            name
            for name in ("TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY")
            # Cloudflare's test keys all carry a long run of zeros
            if not (value := getattr(self, name)) or "0000000000000000" in value
        ]
        if missing:
            raise ValueError(f"APP_ENV=production requires: {', '.join(missing)}")
        weak = [
            name
            for name in ("SECRET_KEY", "JWT_SECRET")
            if len(getattr(self, name)) < _MIN_SECRET_LENGTH
            or getattr(self, name) in _EXAMPLE_SECRETS
        ]
        if self.SECRET_KEY == self.JWT_SECRET:
            weak += [name for name in ("SECRET_KEY", "JWT_SECRET") if name not in weak]
        if weak:
            raise ValueError(
                "APP_ENV=production needs distinct random values of at least "
                f"{_MIN_SECRET_LENGTH} characters, not the .env.example ones, for: "
                f"{', '.join(weak)}"
            )
        return self

    # Value precedence: environment variable > .env > secret files > defaults. Secret files live in
    # /run/secrets, one per variable, named like it (SECRET_KEY, JWT_SECRET, ADMIN_PASSWORD_HASH,
    # DATABASE_URL, VALKEY_URL, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, TURNSTILE_SECRET_KEY,
    # RESEND_API_KEY); a trailing newline is dropped. The directory is read only when it exists.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", secrets_dir=_existing_dir("/run/secrets")
    )


settings = Settings()  # type: ignore
