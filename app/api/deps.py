"""Shared route dependencies: database session, settings and the current user.

Role, active flag and token_version are read from the database on every request (RN-U8),
so deactivating a user or changing a password ends existing sessions immediately.
"""

from typing import Annotated

from fastapi import Cookie, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.session import SESSION_COOKIE, decode_session_token
from app.db.session import get_db
from app.models import User

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_current_user(
    db: DbSession,
    settings: SettingsDep,
    token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> User:
    """Any authenticated, active user, even with something pending (consent, password).

    Only for `/users/me`, `/auth/logout` and the endpoints that resolve what is pending.
    """
    claims = decode_session_token(token, settings) if token else None
    if claims is None:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
    user = await db.get(User, claims.user_id)
    if user is None or not user.is_active or user.token_version != claims.token_version:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
    return user


AnyUser = Annotated[User, Depends(get_current_user)]


async def get_ready_user(user: AnyUser) -> User:
    """Authenticated user with nothing pending. The default for every other endpoint."""
    if user.consent_required:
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
