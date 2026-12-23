"""Dependencias compartidas de las rutas: sesión de base de datos, configuración y usuario actual.

El rol, el estado activo y token_version se leen de la base en cada request (RN-U8), así
que desactivar un usuario o cambiar la contraseña cierra al instante las sesiones abiertas.
"""

from functools import lru_cache
from typing import Annotated

from fastapi import Cookie, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.google import GoogleVerifier, get_google_verifier
from app.core.reader import Reader, get_reader
from app.core.session import SESSION_COOKIE, decode_session_token
from app.core.storage import Storage, get_storage
from app.db.session import SessionLocal, get_db
from app.models import User
from app.services.extraction import ExtractionRunner

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _google_verifier(settings: SettingsDep) -> GoogleVerifier:
    return get_google_verifier(settings)


GoogleVerifierDep = Annotated[GoogleVerifier, Depends(_google_verifier)]


def _storage(settings: SettingsDep) -> Storage:
    return get_storage(settings)


StorageDep = Annotated[Storage, Depends(_storage)]


def _reader(settings: SettingsDep) -> Reader | None:
    return get_reader(settings)


ReaderDep = Annotated[Reader | None, Depends(_reader)]


@lru_cache
def get_extraction_runner() -> ExtractionRunner:
    """Uno solo por proceso: recuerda qué lecturas están corriendo."""
    return ExtractionRunner(SessionLocal)


RunnerDep = Annotated[ExtractionRunner, Depends(get_extraction_runner)]


async def get_current_user(
    db: DbSession,
    settings: SettingsDep,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> User:
    """Usuario autenticado y activo, aunque tenga algo pendiente (consentimiento, contraseña).

    Solo para `/users/me`, `/auth/logout` y los endpoints que resuelven lo pendiente.
    """
    claims = decode_session_token(token, settings) if token else None
    if claims is None:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
    user = await db.get(User, claims.user_id)
    if user is None or not user.is_active or user.token_version != claims.token_version:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
    return user


AnyUser = Annotated[User, Depends(get_current_user)]


async def get_ready_user(user: AnyUser, settings: SettingsDep) -> User:
    """Usuario autenticado sin nada pendiente. Es la dependencia por defecto del resto."""
    if user.needs_consent(settings.terms_version):
        raise AppError(status.HTTP_403_FORBIDDEN, "consent_required")
    if user.must_change_password:
        raise AppError(status.HTTP_403_FORBIDDEN, "password_change_required")
    return user


CurrentUser = Annotated[User, Depends(get_ready_user)]


async def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise AppError(status.HTTP_403_FORBIDDEN, "forbidden")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
