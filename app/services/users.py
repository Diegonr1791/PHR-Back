from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.passwords import hash_password, validate_password_strength
from app.models import User


class EmailTakenError(Exception):
    """Otra cuenta ya usa este email (código de la API: `email_taken`)."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    result = await session.execute(select(User).where(User.email == normalize_email(email)))
    return result.scalar_one_or_none()


async def create_admin(session: AsyncSession, *, email: str, full_name: str, password: str) -> User:
    """Crea el admin inicial (cuenta local).

    El consentimiento queda vacío a propósito: la app lo pide en el primer ingreso (RN-U4).
    """
    validate_password_strength(password)
    if await get_user_by_email(session, email) is not None:
        raise EmailTakenError(email)

    user = User(
        email=normalize_email(email),
        full_name=full_name.strip(),
        hashed_password=hash_password(password),
        auth_provider="local",
        role="admin",
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def update_profile(session: AsyncSession, user: User, changes: dict[str, Any]) -> User:
    """Actualiza los datos que el usuario puede editar de su propia cuenta (nombre y avatar)."""
    for field in ("full_name", "avatar_url"):
        if field in changes:
            setattr(user, field, changes[field])
    await session.commit()
    await session.refresh(user)
    return user
