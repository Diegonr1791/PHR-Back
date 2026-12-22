from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.proxy_secret import ProxySecretMiddleware
from app.core.security_headers import SecurityHeadersMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    custom_settings = settings is not None
    settings = settings or get_settings()
    app = FastAPI(
        title=settings.app_name,
        # Documentación interactiva solo fuera de production.
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.environment != "production" else None,
    )
    if custom_settings:
        # Las rutas leen la configuración con Depends(get_settings): así queda consistente.
        app.dependency_overrides[get_settings] = lambda: settings
    register_error_handlers(app)
    app.include_router(api_router)

    if not settings.is_local:
        # La validación de la configuración garantiza que el secreto exista fuera de local.
        assert settings.proxy_secret is not None
        app.add_middleware(ProxySecretMiddleware, secret=settings.proxy_secret)
    # Va última para quedar afuera de todo: también cubre los 403 del secreto del proxy.
    app.add_middleware(SecurityHeadersMiddleware)

    return app


app = create_app()
