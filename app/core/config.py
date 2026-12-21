from functools import lru_cache
from typing import Literal, Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32
# Solo para ENVIRONMENT=local: permite levantar la app sin configurar un secreto.
LOCAL_JWT_SECRET = "local-development-only-jwt-secret-not-for-real-use"

# Parámetros de libpq en la URL que asyncpg no entiende.
_UNSUPPORTED_DB_PARAMS = {"sslmode", "channel_binding"}


def normalize_database_url(url: str) -> str:
    """Acepta una URL de libpq (como la muestra Neon) y la adapta a SQLAlchemy + asyncpg.

    - `postgres://` / `postgresql://` -> `postgresql+asyncpg://`
    - `sslmode=require` -> `ssl=require`; `channel_binding` se descarta.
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
    """Configuración de la app, leída de variables de entorno (y de `.env` en local)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["local", "staging", "production"] = "local"
    app_name: str = "PHR API"
    log_level: str = "INFO"

    # Se aceptan URLs `postgresql://...?sslmode=require` y se normalizan.
    database_url: str = "postgresql+asyncpg://phr:phr@localhost:5432/phr"

    # Secreto que manda el Worker de Cloudflare en `X-Proxy-Secret`. Obligatorio fuera de local.
    proxy_secret: str | None = None

    # Firma el JWT de la sesión. Obligatorio fuera de local; en local usa un valor fijo.
    jwt_secret: str | None = None
    session_days: int = 7

    # Registro con email y contraseña, y primer ingreso con Google. Cerrado en staging.
    registration_enabled: bool = True
    # Client ID de OAuth de la web (valor público, también se le pasa al frontend).
    google_client_id: str | None = None
    # Versión de los términos aceptados; cambiarla vuelve a pedir el consentimiento a todos.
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
        # Local corre en http://localhost sin TLS; todo lo demás es HTTPS.
        return not self.is_local


@lru_cache
def get_settings() -> Settings:
    return Settings()
