"""In-memory sliding-window rate limit per client IP (login, register).

Enough for a single Render instance: counters reset on restart, which is acceptable for
5 attempts per minute. The client IP comes from `X-Forwarded-For`, set by the Cloudflare
Worker and applied by Uvicorn's `--proxy-headers`; requests that skip the Worker are
already rejected by the proxy secret.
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
        """Register an attempt. Returns None if allowed, or seconds until the next one is."""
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
    """Build a route dependency: `dependencies=[Depends(rate_limit(auth_limiter, "login"))]`."""

    async def dependency(request: Request) -> None:
        retry_after = limiter.hit(f"{scope}:{client_ip(request)}")
        if retry_after is not None:
            raise AppError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too_many_attempts",
                headers={"Retry-After": str(max(1, round(retry_after)))},
            )

    return dependency


# Shared by login and register: 5 attempts per minute per IP.
auth_limiter = RateLimiter(limit=5, window_seconds=60)
