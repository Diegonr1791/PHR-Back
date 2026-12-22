import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.passwords import hash_password
from app.models import AdminAuditLog, User

HASH = hash_password("clave-segura-123")


def make_user(**overrides: Any) -> User:
    data: dict[str, Any] = {
        "email": f"user-{uuid.uuid4().hex[:8]}@example.com",
        "full_name": "Ana Pérez",
        "auth_provider": "local",
        "hashed_password": HASH,
    }
    data.update(overrides)
    return User(**data)


async def test_defaults(db_session: AsyncSession) -> None:
    user = make_user()
    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)

    assert isinstance(user.id, uuid.UUID)
    assert user.role == "user"
    assert user.is_active is True
    assert user.must_change_password is False
    assert user.token_version == 0
    assert user.created_at is not None
    assert user.needs_consent("2026-12") is True
    assert user.has_password is True


async def test_google_user_without_password(db_session: AsyncSession) -> None:
    user = make_user(auth_provider="google", hashed_password=None, google_sub="g-123")
    db_session.add(user)
    await db_session.flush()

    assert user.has_password is False


async def test_email_is_unique(db_session: AsyncSession) -> None:
    db_session.add(make_user(email="ana@example.com"))
    await db_session.flush()
    db_session.add(make_user(email="ana@example.com"))

    with pytest.raises(IntegrityError, match="uq_users_email"):
        await db_session.flush()


async def test_google_sub_is_unique(db_session: AsyncSession) -> None:
    db_session.add(make_user(auth_provider="google", hashed_password=None, google_sub="g-1"))
    await db_session.flush()
    db_session.add(make_user(auth_provider="google", hashed_password=None, google_sub="g-1"))

    with pytest.raises(IntegrityError, match="uq_users_google_sub"):
        await db_session.flush()


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"email": "Ana@Example.com"}, "ck_users_email_normalized"),
        ({"email": " ana@example.com"}, "ck_users_email_normalized"),
        ({"role": "superadmin"}, "ck_users_role_valid"),
        ({"auth_provider": "facebook"}, "ck_users_auth_provider_valid"),
        ({"hashed_password": None}, "ck_users_local_has_password"),
        ({"auth_provider": "both", "google_sub": None}, "ck_users_google_has_sub"),
        ({"is_active": False}, "ck_users_inactive_has_deactivated_at"),
    ],
)
async def test_check_constraints(
    db_session: AsyncSession, overrides: dict[str, Any], constraint: str
) -> None:
    db_session.add(make_user(**overrides))

    with pytest.raises(IntegrityError, match=constraint):
        await db_session.flush()


async def test_deactivated_user_is_valid(db_session: AsyncSession) -> None:
    admin = make_user(role="admin")
    db_session.add(admin)
    await db_session.flush()
    user = make_user(is_active=False, deactivated_at=datetime.now(UTC), deactivated_by=admin.id)
    db_session.add(user)

    await db_session.flush()


async def test_audit_entry(db_session: AsyncSession) -> None:
    admin, target = make_user(role="admin"), make_user()
    db_session.add_all([admin, target])
    await db_session.flush()
    entry = AdminAuditLog(
        admin_id=admin.id,
        target_user_id=target.id,
        action="user.update",
        changes={"role": {"old": "user", "new": "admin"}},
    )
    db_session.add(entry)
    await db_session.flush()
    await db_session.refresh(entry)

    assert entry.changes == {"role": {"old": "user", "new": "admin"}}
    assert entry.created_at is not None


async def test_audit_action_must_be_known(db_session: AsyncSession) -> None:
    target = make_user()
    db_session.add(target)
    await db_session.flush()
    db_session.add(AdminAuditLog(target_user_id=target.id, action="user.delete"))

    with pytest.raises(IntegrityError, match="ck_admin_audit_log_action_valid"):
        await db_session.flush()
