"""Sesión: un JWT con solo `sub` (id del usuario) y `tv` (token_version) en una cookie httpOnly."""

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
    """Devuelve los claims, o None si el token es inválido, fue alterado o venció."""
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
    # Sin `domain`: la cookie queda atada al host que sirve la página (el del Worker).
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
