import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.passwords import WeakPasswordError, verify_password
from app.services.users import EmailTakenError, create_admin, get_user_by_email


async def test_creates_an_admin_with_normalized_email(db_session: AsyncSession) -> None:
    user = await create_admin(
        db_session, email="  Diego@Example.COM ", full_name=" Diego ", password="clave-segura-123"
    )

    assert user.email == "diego@example.com"
    assert user.full_name == "Diego"
    assert user.role == "admin"
    assert user.auth_provider == "local"
    assert user.is_active is True
    assert user.hashed_password is not None
    assert verify_password("clave-segura-123", user.hashed_password)
    # El admin inicial acepta los términos en su primer ingreso.
    assert user.needs_consent("2026-12") is True
    assert await get_user_by_email(db_session, "DIEGO@example.com") is not None


async def test_rejects_an_email_already_taken(db_session: AsyncSession) -> None:
    await create_admin(
        db_session, email="diego@example.com", full_name="Diego", password="clave-segura-123"
    )

    with pytest.raises(EmailTakenError):
        await create_admin(
            db_session, email="DIEGO@example.com", full_name="Otro", password="clave-segura-456"
        )


async def test_rejects_a_weak_password(db_session: AsyncSession) -> None:
    with pytest.raises(WeakPasswordError):
        await create_admin(
            db_session, email="diego@example.com", full_name="Diego", password="corta"
        )
