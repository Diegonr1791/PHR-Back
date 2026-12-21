from functools import lru_cache
from typing import Literal, Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32
# Only for ENVIRONMENT=local: lets the app run without configuring a secret.
LOCAL_JWT_SECRET = "local-development-only-jwt-secret-not-for-real-use"

# libpq query params that asyncpg does not understand.
_UNSUPPORTED_DB_PARAMS = {"sslmode", "channel_binding"}


def normalize_database_url(url: str) -> str:
    """Accept a plain libpq URL (as Neon shows it) and adapt it to SQLAlchemy + asyncpg.

    - `postgres://` / `postgresql://` -> `postgresql+asyncpg://`
    - `sslmode=require` -> `ssl=require`; `channel_binding` is dropped.
    """
    parts = urlsplit(url)
    scheme = parts.scheme
    if scheme in {"postgres", "postgresql"}:
        scheme = "postgresql+asyncpg"

    params = parse_qsl(parts.query, keep_blank_values=True)
    sslmode = next((value for key, value in params if key == "sslmode"), None)
    kept = [(key, value) for key, value in params if key not in _UNSUPPORTED_DB_PARAMS]
    if sslmode and sslmode != "disable" and not any(key == "ssl" for key, _ in kept):
        kept.append(("ssl", sslmode))

    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment))


class Settings(BaseSettings):
    """Application settings loaded from environment variables (and `.env` in local)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["local", "staging", "production"] = "local"
    app_name: str = "PHR API"
    log_level: str = "INFO"

    # Plain `postgresql://...?sslmode=require` URLs are accepted and normalized.
    database_url: str = "postgresql+asyncpg://phr:phr@localhost:5432/phr"

    # Shared secret sent by the Cloudflare Worker in `X-Proxy-Secret`. Required outside local.
    proxy_secret: str | None = None

    # Signs the session JWT. Required outside local; in local a fixed dev value is used.
    jwt_secret: str | None = None
    session_days: int = 7

    # Registration with email/password and first Google login. Closed in staging.
    registration_enabled: bool = True
    # OAuth client ID of the web app (public value, also sent to the frontend).
    google_client_id: str | None = None
    # Version of the terms the user accepts; bump it to ask everyone again.
    terms_version: str = "2026-12"

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @field_validator("proxy_secret", "jwt_secret", "google_client_id")
    @classmethod
    def _empty_is_none(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def _require_proxy_secret_outside_local(self) -> Self:
        if self.is_local:
            return self
        for name in ("proxy_secret", "jwt_secret"):
            value = getattr(self, name)
            if value is None or len(value) < MIN_SECRET_LENGTH:
                raise ValueError(
                    f"{name.upper()} must be set (at least {MIN_SECRET_LENGTH} characters) "
                    f"when ENVIRONMENT={self.environment}"
                )
        return self

    @property
    def is_local(self) -> bool:
        return self.environment == "local"

    @property
    def session_secret(self) -> str:
        return self.jwt_secret or LOCAL_JWT_SECRET

    @property
    def cookie_secure(self) -> bool:
        # Local runs on plain http://localhost; everything else is HTTPS.
        return not self.is_local


@lru_cache
def get_settings() -> Settings:
    return Settings()
