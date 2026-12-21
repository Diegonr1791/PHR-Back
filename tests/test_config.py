import pytest
from pydantic import ValidationError

from app.core.config import Settings, normalize_database_url

SECRET = "s" * 32


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgresql://u:p@ep-x.us-east-1.aws.neon.tech/phr?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://u:p@ep-x.us-east-1.aws.neon.tech/phr?ssl=require",
        ),
        ("postgres://u:p@host:5432/db", "postgresql+asyncpg://u:p@host:5432/db"),
        (
            "postgresql+asyncpg://phr:phr@localhost:5432/phr",
            "postgresql+asyncpg://phr:phr@localhost:5432/phr",
        ),
        ("postgresql://u:p@host/db?sslmode=disable", "postgresql+asyncpg://u:p@host/db"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_local_does_not_require_proxy_secret() -> None:
    settings = Settings(environment="local", proxy_secret="")

    assert settings.proxy_secret is None


@pytest.mark.parametrize("secret", [None, "", "too-short"])
def test_staging_requires_a_long_proxy_secret(secret: str | None) -> None:
    with pytest.raises(ValidationError, match="PROXY_SECRET"):
        Settings(environment="staging", proxy_secret=secret)


def test_staging_accepts_a_long_proxy_secret() -> None:
    settings = Settings(environment="staging", proxy_secret=SECRET, jwt_secret=SECRET)

    assert settings.proxy_secret == SECRET


def test_staging_requires_a_long_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(environment="staging", proxy_secret=SECRET, jwt_secret="short")


def test_cookies_are_secure_outside_local() -> None:
    assert Settings(environment="local").cookie_secure is False
    assert (
        Settings(environment="staging", proxy_secret=SECRET, jwt_secret=SECRET).cookie_secure
        is True
    )
