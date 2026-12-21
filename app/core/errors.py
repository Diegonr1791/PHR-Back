"""Error format of the API contract: `{"code": "...", "message": "..."}`.

`code` is stable, in English, and is what the frontend switches on. `message` is a short
Spanish fallback; the frontend has its own texts per code and only shows it for unknown codes.
"""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Default Spanish message per code.
MESSAGES: dict[str, str] = {
    "not_authenticated": "Tu sesión expiró. Volvé a ingresar.",
    "forbidden": "No tenés permisos para hacer esto.",
    "csrf_failed": "La sesión de seguridad expiró. Recargá la página e intentá de nuevo.",
    "too_many_attempts": "Demasiados intentos. Esperá un minuto y volvé a probar.",
    "consent_required": "Tenés que aceptar los términos para continuar.",
    "password_change_required": "Tenés que cambiar tu contraseña para continuar.",
    "validation_error": "Revisá los datos ingresados.",
    "not_found": "No encontramos lo que buscabas.",
    "method_not_allowed": "Operación no permitida.",
    "internal_error": "Ocurrió un error inesperado. Intentá de nuevo en unos minutos.",
}


def error_body(code: str, message: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message or MESSAGES.get(code, code), **extra}


class AppError(Exception):
    """Raise from services or dependencies; rendered with the contract format."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


async def _app_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return JSONResponse(
        error_body(exc.code, exc.message), status_code=exc.status_code, headers=exc.headers
    )


async def _validation_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Field paths and error types only: never echo the submitted values (passwords!).
    errors = [
        {"field": ".".join(str(part) for part in err["loc"][1:]), "type": err["type"]}
        for err in exc.errors()
    ]
    return JSONResponse(
        error_body("validation_error", errors=errors),
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


_HTTP_CODES = {404: "not_found", 405: "method_not_allowed", 401: "not_authenticated"}


async def _http_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_CODES.get(exc.status_code, "internal_error")
    return JSONResponse(error_body(code), status_code=exc.status_code, headers=exc.headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
