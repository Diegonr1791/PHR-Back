from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables (and `.env` in local)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["local", "staging", "production"] = "local"
    app_name: str = "PHR API"
    log_level: str = "INFO"

    # postgresql+asyncpg://user:password@host:port/dbname
    database_url: str = "postgresql+asyncpg://phr:phr@localhost:5432/phr"

    # Shared secret sent by the Cloudflare Pages Function. Not required in local.
    proxy_secret: str | None = None

    @property
    def is_local(self) -> bool:
        return self.environment == "local"


@lru_cache
def get_settings() -> Settings:
    return Settings()
