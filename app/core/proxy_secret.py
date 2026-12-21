import hmac
import json

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import error_body

# El health check de Render llama directo al servicio, así que /health queda abierto.
# No revela nada más que "el proceso está levantado".
PUBLIC_PATHS = frozenset({"/health"})

_FORBIDDEN_BODY = json.dumps(error_body("forbidden")).encode()


class ProxySecretMiddleware:
    """Rechaza toda petición que no pasó por el Worker de Cloudflare.

    El Worker agrega `X-Proxy-Secret`; las peticiones que llegan directo a Render no lo traen.
    Es ASGI puro (no BaseHTTPMiddleware) para no sumar costo a las respuestas en streaming.
    """

    def __init__(self, app: ASGIApp, secret: str) -> None:
        self.app = app
        self._secret = secret.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return

        provided = next(
            (value for name, value in scope["headers"] if name == b"x-proxy-secret"), b""
        )
        if hmac.compare_digest(provided, self._secret):
            await self.app(scope, receive, send)
            return

        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(_FORBIDDEN_BODY)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": _FORBIDDEN_BODY})
