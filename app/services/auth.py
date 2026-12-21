"""Registro, login, cambio de contraseña y consentimiento.

Los errores se lanzan como `AppError` con los códigos del contrato. El login no dice si el
email existe: un email desconocido y una contraseña incorrecta dan el mismo
`invalid_credentials`, y en los dos casos se calcula un hash para que el tiempo no lo delate.
"""

from datetime import UTC, datetime

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.passwords import (
    WeakPasswordError,
    hash_password,
    validate_password_strength,
    verify_password,
)
from app.models import User
from app.services.users import get_user_by_email, normalize_email

# Hash de una contraseña que nadie usa: se verifica contra él cuando el email no existe.
_DUMMY_HASH = hash_password("dummy-password-for-timing-0")


def _check_password_policy(password: str) -> None:
    try:
        validate_password_strength(password)
    except WeakPasswordError as exc:
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "weak_password") from exc


def _check_consent(accepted: bool, terms_version: str, settings: Settings) -> None:
    if not accepted or terms_version != settings.terms_version:
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "consent_required")


async def register(
    db: AsyncSession,
    *,
    full_name: str,
    email: str,
    password: str,
    accept_terms: bool,
    terms_version: str,
    settings: Settings,
) -> User:
    if not settings.registration_enabled:
        raise AppError(status.HTTP_403_FORBIDDEN, "registration_closed")
    _check_consent(accept_terms, terms_version, settings)
    _check_password_policy(password)
    if await get_user_by_email(db, email) is not None:
        raise AppError(status.HTTP_409_CONFLICT, "email_taken")

    user = User(
        email=normalize_email(email),
        full_name=full_name,
        hashed_password=hash_password(password),
        auth_provider="local",
        role="user",
        consent_accepted_at=datetime.now(UTC),
        terms_version=settings.terms_version,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        # Dos registros simultáneos con el mismo email: el índice único decide.
        await db.rollback()
        raise AppError(status.HTTP_409_CONFLICT, "email_taken") from exc
    await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, *, email: str, password: str) -> User:
    user = await get_user_by_email(db, email)
    if user is None:
        verify_password(password, _DUMMY_HASH)
        raise AppError(status.HTTP_401_UNAUTHORIZED, "invalid_credentials")
    if user.hashed_password is None:
        # Cuenta solo de Google (RN-U1).
        raise AppError(status.HTTP_401_UNAUTHORIZED, "use_google_login")
    if not verify_password(password, user.hashed_password):
        raise AppError(status.HTTP_401_UNAUTHORIZED, "invalid_credentials")
    # Recién con la contraseña correcta se informa que la cuenta está desactivada.
    if not user.is_active:
        raise AppError(status.HTTP_403_FORBIDDEN, "account_disabled")
    return user


async def change_password(
    db: AsyncSession, user: User, *, current_password: str, new_password: str
) -> User:
    """Cambia la contraseña y corta todas las sesiones anteriores (incrementa token_version)."""
    if user.hashed_password is None:
        raise AppError(status.HTTP_400_BAD_REQUEST, "no_local_password")
    if not verify_password(current_password, user.hashed_password):
        raise AppError(status.HTTP_400_BAD_REQUEST, "wrong_password")
    _check_password_policy(new_password)

    user.hashed_password = hash_password(new_password)
    user.must_change_password = False
    user.token_version += 1
    await db.commit()
    await db.refresh(user)
    return user


async def accept_consent(
    db: AsyncSession, user: User, *, terms_version: str, settings: Settings
) -> User:
    _check_consent(True, terms_version, settings)
    user.consent_accepted_at = datetime.now(UTC)
    user.terms_version = settings.terms_version
    await db.commit()
    await db.refresh(user)
    return user
