"""Verificación del ID token que entrega Google Identity Services en el navegador.

google-auth es bloqueante (baja los certificados de Google con requests), así que la
verificación corre en un thread aparte para no frenar el event loop.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import requests
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings

# Una sola sesión HTTP reutiliza la conexión con los servidores de Google.
_http = requests.Session()


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    full_name: str | None
    avatar_url: str | None


GoogleVerifier = Callable[[str], Awaitable[GoogleIdentity | None]]


def _verify_sync(token: str, client_id: str) -> GoogleIdentity | None:
    try:
        # google-auth no tipa esta función; devuelve el dict de claims ya validados.
        claims = id_token.verify_oauth2_token(  # type: ignore[no-untyped-call]
            token, Request(session=_http), audience=client_id, clock_skew_in_seconds=10
        )
    except (ValueError, GoogleAuthError):
        return None
    # Sin email verificado no se puede vincular ni crear la cuenta de forma segura.
    if not claims.get("email") or claims.get("email_verified") is not True:
        return None
    return GoogleIdentity(
        sub=str(claims["sub"]),
        email=str(claims["email"]),
        full_name=claims.get("name"),
        avatar_url=claims.get("picture"),
    )


def get_google_verifier(settings: Settings) -> GoogleVerifier:
    """Devuelve la función que valida tokens contra el Client ID configurado.

    Sin `GOOGLE_CLIENT_ID` ningún token es válido. En los tests se reemplaza por un falso.
    """

    async def verify(token: str) -> GoogleIdentity | None:
        if not settings.google_client_id:
            return None
        return await run_in_threadpool(_verify_sync, token, settings.google_client_id)

    return verify
