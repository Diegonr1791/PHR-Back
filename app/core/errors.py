"""Formato de errores del contrato de la API: `{"code": "...", "message": "..."}`.

`code` es estable, en inglés, y es lo que usa el frontend para elegir su texto. `message` es un
texto corto de respaldo en español; el frontend tiene sus propios textos por código y solo lo
muestra para códigos que no conoce.
"""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Mensaje en español por defecto para cada código.
MESSAGES: dict[str, str] = {
    "not_authenticated": "Tu sesión expiró. Volvé a ingresar.",
    "forbidden": "No tenés permisos para hacer esto.",
    "csrf_failed": "La sesión de seguridad expiró. Recargá la página e intentá de nuevo.",
    "too_many_attempts": "Demasiados intentos. Esperá un minuto y volvé a probar.",
    "consent_required": "Tenés que aceptar los términos para continuar.",
    "password_change_required": "Tenés que cambiar tu contraseña para continuar.",
    "registration_closed": "El registro de cuentas nuevas está cerrado.",
    "email_taken": "Ya existe una cuenta con ese email.",
    "weak_password": "La contraseña tiene que tener al menos 10 caracteres, una letra y un número.",
    "invalid_credentials": "Email o contraseña incorrectos.",
    "use_google_login": "Esta cuenta ingresa con Google.",
    "account_disabled": "Tu cuenta está desactivada.",
    "invalid_google_token": "No pudimos validar tu cuenta de Google. Intentá de nuevo.",
    "no_local_password": "Tu cuenta no tiene contraseña: ingresás con Google.",
    "wrong_password": "La contraseña actual no es correcta.",
    "user_not_found": "No encontramos ese usuario.",
    "cannot_change_own_role": "No podés cambiar tu propio rol.",
    "cannot_deactivate_self": "No podés desactivar tu propia cuenta.",
    "cannot_reset_own_password": "Para cambiar tu contraseña usá tu perfil.",
    "last_admin": "Tiene que quedar al menos un administrador activo.",
    "google_only_account": "La cuenta ingresa solo con Google: no tiene contraseña.",
    "record_not_found": "No encontramos ese estudio.",
    "biomarker_not_found": "No encontramos ese análisis.",
    "biomarker_exists": "Ya hay un análisis con ese nombre.",
    "duplicate_biomarker": "El mismo análisis aparece dos veces en el estudio.",
    "record_changed": "El estudio cambió en otra pestaña. Recargá la página.",
    "study_date_required": "Falta la fecha del estudio.",
    "study_date_in_future": "La fecha del estudio no puede ser posterior a hoy.",
    "file_not_found": "No encontramos ese archivo.",
    "unsupported_file_type": "El archivo tiene que ser PDF, JPG, PNG o WEBP.",
    "file_too_large": "El archivo supera los 20 MB.",
    "unreadable_file": "No pudimos abrir el archivo. Puede estar dañado o tener contraseña.",
    "too_many_files": "Un estudio puede tener hasta 10 archivos.",
    "invalid_record_status": "El estudio ya no permite esa acción. Recargá la página.",
    "no_files": "Subí al menos un archivo para leer el estudio.",
    "ai_daily_limit": "Llegaste al máximo de lecturas por hoy. Probá mañana.",
    "ai_unavailable": "La lectura automática no está disponible en este momento.",
    "storage_unavailable": "No pudimos acceder a los archivos. Intentá de nuevo en unos minutos.",
    "visit_not_found": "No encontramos esa visita.",
    "visit_changed": "La visita cambió en otra pestaña. Recargá la página.",
    "visit_not_deleted": "Esa visita no está eliminada. Recargá la página.",
    "visit_date_in_future": "La fecha de la visita no puede ser posterior a hoy.",
    "duplicate_medication": "El mismo medicamento aparece dos veces en la visita.",
    "validation_error": "Revisá los datos ingresados.",
    "not_found": "No encontramos lo que buscabas.",
    "method_not_allowed": "Operación no permitida.",
    "internal_error": "Ocurrió un error inesperado. Intentá de nuevo en unos minutos.",
}


def error_body(code: str, message: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message or MESSAGES.get(code, code), **extra}


class AppError(Exception):
    """Se lanza desde services o dependencias; se responde con el formato del contrato."""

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
    # Solo el campo y el tipo de error: nunca se repiten los valores enviados (¡contraseñas!).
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
