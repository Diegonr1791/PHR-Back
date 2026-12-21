import hmac
import json

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import error_body

# Render's health check calls the service directly, so liveness stays open.
# It reveals nothing beyond "the process is up".
PUBLIC_PATHS = frozenset({"/health"})

_FORBIDDEN_BODY = json.dumps(error_body("forbidden")).encode()


class ProxySecretMiddleware:
    """Reject any request that did not come through the Cloudflare Worker.

    The Worker adds `X-Proxy-Secret`; requests that hit Render directly don't have it.
    Pure ASGI (not BaseHTTPMiddleware) so it adds no overhead to streaming responses.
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
