"""Límite de intentos en memoria, con ventana deslizante por IP del cliente (login, registro).

Alcanza para una sola instancia de Render: los contadores se reinician al reiniciar, algo
aceptable para 5 intentos por minuto. La IP del cliente viene de `X-Forwarded-For`, que pone
el Worker de Cloudflare y aplica `--proxy-headers` de Uvicorn; las peticiones que no pasan
por el Worker ya las rechaza el secreto del proxy.
"""

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable

from fastapi import Request, status

from app.core.errors import AppError


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: defaultdict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str, now: float | None = None) -> float | None:
        """Registra un intento. Devuelve None si se permite, o los segundos hasta el próximo."""
        now = time.monotonic() if now is None else now
        hits = self._hits[key]
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return self.window - (now - hits[0])
        hits.append(now)
        return None

    def reset(self) -> None:
        self._hits.clear()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limit(limiter: RateLimiter, scope: str) -> Callable[[Request], Awaitable[None]]:
    """Arma una dependencia de ruta: `dependencies=[Depends(rate_limit(auth_limiter, "login"))]`."""

    async def dependency(request: Request) -> None:
        retry_after = limiter.hit(f"{scope}:{client_ip(request)}")
        if retry_after is not None:
            raise AppError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too_many_attempts",
                headers={"Retry-After": str(max(1, round(retry_after)))},
            )

    return dependency


# Compartido por login y registro: 5 intentos por minuto por IP.
auth_limiter = RateLimiter(limit=5, window_seconds=60)
