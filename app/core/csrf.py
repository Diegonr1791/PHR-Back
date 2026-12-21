"""Protección CSRF por double submit.

`GET /auth/csrf` pone una cookie `csrf_token` aleatoria que JavaScript puede leer. Toda
petición que modifica datos (POST, PUT, PATCH, DELETE), login incluido, tiene que repetirla
en `X-CSRF-Token`. Una página de otro sitio puede hacer que el navegador mande la cookie,
pero no puede leerla para poner el header.
"""

import hmac
import secrets
from typing import Annotated

from fastapi import Cookie, Header, Request, Response, status

from app.core.config import Settings
from app.core.errors import AppError

CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def issue_csrf_cookie(response: Response, settings: Settings) -> str:
    token = secrets.token_urlsafe(32)
    response.set_cookie(
        CSRF_COOKIE,
        token,
        max_age=settings.session_days * 24 * 3600,
        path="/",
        httponly=False,  # el frontend la lee para mandar el header
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return token


async def require_csrf(
    request: Request,
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    csrf_header: Annotated[str | None, Header(alias=CSRF_HEADER)] = None,
) -> None:
    """Dependencia de router: controla los métodos que modifican datos y deja pasar el resto."""
    if request.method in SAFE_METHODS:
        return
    if (
        not csrf_cookie
        or not csrf_header
        or not hmac.compare_digest(csrf_cookie.encode(), csrf_header.encode())
    ):
        raise AppError(status.HTTP_403_FORBIDDEN, "csrf_failed")
