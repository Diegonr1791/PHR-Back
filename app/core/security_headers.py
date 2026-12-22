"""Headers de seguridad para todas las respuestas de la API.

La API solo devuelve JSON, y casi todo son datos personales o de salud: por defecto nada se
guarda en caché (`no-store`), nada se interpreta como otro tipo de contenido (`nosniff`) y
nada se puede cargar en un iframe. Si una ruta ya puso uno de estos headers, se respeta.

`/docs` (que no existe en production) necesita cargar Swagger UI desde un CDN, así que ahí
no se aplica la Content-Security-Policy.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/openapi.json"})

_BASE_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"cross-origin-resource-policy", b"same-origin"),
)
_CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")


class SecurityHeadersMiddleware:
    """Suma los headers de seguridad a cada respuesta. Es ASGI puro, como ProxySecretMiddleware."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        extra = _BASE_HEADERS if scope["path"] in DOCS_PATHS else (*_BASE_HEADERS, _CSP)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend(item for item in extra if item[0] not in present)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
