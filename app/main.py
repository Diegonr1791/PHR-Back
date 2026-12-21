from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.proxy_secret import ProxySecretMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title=settings.app_name,
        # Interactive docs only outside production.
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.environment != "production" else None,
    )
    app.include_router(api_router)

    if not settings.is_local:
        # Settings validation guarantees the secret exists outside local.
        assert settings.proxy_secret is not None
        app.add_middleware(ProxySecretMiddleware, secret=settings.proxy_secret)

    return app


app = create_app()
