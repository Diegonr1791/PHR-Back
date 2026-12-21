"""Session: a JWT with only `sub` (user id) and `tv` (token_version) in an httpOnly cookie."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Response

from app.core.config import Settings

SESSION_COOKIE = "access_token"
_ALGORITHM = "HS256"


@dataclass(frozen=True)
class SessionClaims:
    user_id: uuid.UUID
    token_version: int


def create_session_token(user_id: uuid.UUID, token_version: int, settings: Settings) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "tv": token_version,
        "iat": now,
        "exp": now + timedelta(days=settings.session_days),
    }
    return jwt.encode(payload, settings.session_secret, algorithm=_ALGORITHM)


def decode_session_token(token: str, settings: Settings) -> SessionClaims | None:
    """Return the claims, or None if the token is invalid, tampered or expired."""
    try:
        payload = jwt.decode(
            token,
            settings.session_secret,
            algorithms=[_ALGORITHM],
            options={"require": ["sub", "tv", "exp"]},
        )
        return SessionClaims(user_id=uuid.UUID(payload["sub"]), token_version=int(payload["tv"]))
    except (jwt.PyJWTError, ValueError, TypeError):
        return None


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    # No `domain`: the cookie stays bound to the host serving the page (the Worker's).
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_days * 24 * 3600,
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )
