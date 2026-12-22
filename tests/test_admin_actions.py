"""Acciones de administración: editar, desactivar, reactivar y contraseña temporal."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.passwords import validate_password_strength, verify_password
from app.core.session import SESSION_COOKIE, create_session_token
from app.models import AdminAuditLog, User
from app.services import admin as admin_service
from tests.test_admin_queries import (  # noqa: F401  (admin_client es la fixture `client`)
    DETAIL_FIELDS,
    admin_client,
    as_admin,
    make_admin,
)
from tests.test_auth import PASSWORD, SETTINGS, assert_error, csrf, login_as, make_user


async def audit_of(db: AsyncSession, user: User) -> list[AdminAuditLog]:
    result = await db.scalars(
        select(AdminAuditLog)
        .where(AdminAuditLog.target_user_id == user.id)
        .order_by(AdminAuditLog.created_at)
    )
    return list(result)


async def only_active_admin(db: AsyncSession, admin: User) -> None:
    """Deja a `admin` como único admin activo (la transacción del test se revierte al final)."""
    await db.execute(
        update(User)
        .where(User.role == "admin", User.id != admin.id)
        .values(is_active=False, deactivated_at=admin.created_at)
    )


async def session_is_closed(client: AsyncClient, user: User, old_token_version: int) -> bool:
    """Una cookie emitida antes de la acción ya no sirve."""
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, create_session_token(user.id, old_token_version, SETTINGS))
    return (await client.get("/v1/users/me")).status_code == 401


ACTIONS = [
    ("PATCH", "", {"full_name": "Otro"}),
    ("POST", "/deactivate", None),
    ("POST", "/reactivate", None),
    ("POST", "/temp-password", None),
]


# --- Permisos y CSRF --------------------------------------------------------------


@pytest.mark.parametrize(("method", "suffix", "body"), ACTIONS)
async def test_actions_require_csrf(
    client: AsyncClient, db_session: AsyncSession, method: str, suffix: str, body: Any
) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session)

    response = await client.request(method, f"/v1/admin/users/{user.id}{suffix}", json=body)

    assert_error(response, 403, "csrf_failed")


@pytest.mark.parametrize(("method", "suffix", "body"), ACTIONS)
async def test_actions_require_admin(
    client: AsyncClient, db_session: AsyncSession, method: str, suffix: str, body: Any
) -> None:
    login_as(client, await make_user(db_session))
    target = await make_user(db_session)

    response = await client.request(
        method, f"/v1/admin/users/{target.id}{suffix}", json=body, headers=await csrf(client)
    )

    assert_error(response, 403, "forbidden")


@pytest.mark.parametrize(("method", "suffix", "body"), ACTIONS)
async def test_actions_user_not_found(
    client: AsyncClient, db_session: AsyncSession, method: str, suffix: str, body: Any
) -> None:
    await as_admin(client, db_session)

    response = await client.request(
        method, f"/v1/admin/users/{uuid.uuid4()}{suffix}", json=body, headers=await csrf(client)
    )

    assert_error(response, 404, "user_not_found")


# --- Editar -----------------------------------------------------------------------


async def test_update_user(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)
    user = await make_user(db_session, full_name="Ana Pérez", email="ana.vieja@example.com")

    response = await client.patch(
        f"/v1/admin/users/{user.id}",
        json={
            "full_name": " Ana María Pérez ",
            "email": " Ana.Nueva@Example.com ",
            "role": "admin",
        },
        headers=await csrf(client),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == DETAIL_FIELDS
    assert body["full_name"] == "Ana María Pérez"
    assert body["email"] == "ana.nueva@example.com"
    assert body["role"] == "admin"
    [entry] = await audit_of(db_session, user)
    assert entry.action == "user.update"
    assert entry.admin_id == admin.id
    assert entry.changes == {
        "full_name": {"old": "Ana Pérez", "new": "Ana María Pérez"},
        "email": {"old": "ana.vieja@example.com", "new": "ana.nueva@example.com"},
        "role": {"old": "user", "new": "admin"},
    }


async def test_update_audits_only_real_changes(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session, full_name="Ana Pérez")
    headers = await csrf(client)

    same = await client.patch(
        f"/v1/admin/users/{user.id}",
        json={"full_name": "Ana Pérez", "email": user.email.upper(), "role": "user"},
        headers=headers,
    )
    renamed = await client.patch(
        f"/v1/admin/users/{user.id}",
        json={"full_name": "Ana P.", "role": "user"},
        headers=headers,
    )

    assert same.status_code == 200
    assert renamed.status_code == 200
    [entry] = await audit_of(db_session, user)
    assert entry.changes == {"full_name": {"old": "Ana Pérez", "new": "Ana P."}}


async def test_update_email_taken(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    other = await make_user(db_session)
    user = await make_user(db_session)

    response = await client.patch(
        f"/v1/admin/users/{user.id}",
        json={"email": other.email.upper()},
        headers=await csrf(client),
    )

    assert_error(response, 409, "email_taken")
    assert await audit_of(db_session, user) == []


async def test_cannot_change_own_role(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)

    response = await client.patch(
        f"/v1/admin/users/{admin.id}", json={"role": "user"}, headers=await csrf(client)
    )

    assert_error(response, 400, "cannot_change_own_role")


async def test_admin_can_edit_own_name(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)

    response = await client.patch(
        f"/v1/admin/users/{admin.id}",
        json={"full_name": "Diego", "role": "admin"},
        headers=await csrf(client),
    )

    assert response.status_code == 200
    assert response.json()["full_name"] == "Diego"


async def test_demote_another_admin(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    other_admin = await make_admin(db_session)

    response = await client.patch(
        f"/v1/admin/users/{other_admin.id}", json={"role": "user"}, headers=await csrf(client)
    )

    assert response.status_code == 200
    assert response.json()["role"] == "user"


async def test_last_admin_keeps_the_role(db_session: AsyncSession) -> None:
    # Por la API no se llega: quien actúa también es un admin activo. Se prueba la regla igual.
    actor = await make_admin(db_session, is_active=False, deactivated_at=datetime.now(UTC))
    last = await make_admin(db_session)
    await only_active_admin(db_session, last)

    with pytest.raises(AppError) as error:
        await admin_service.update_user(db_session, actor, last, {"role": "user"})

    assert error.value.code == "last_admin"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"full_name": None}, "full_name"),
        ({"full_name": "  "}, "full_name"),
        ({"email": "no-es-un-email"}, "email"),
        ({"email": None}, "email"),
        ({"role": "superadmin"}, "role"),
        ({"role": None}, "role"),
    ],
)
async def test_update_validation(
    client: AsyncClient, db_session: AsyncSession, body: dict[str, Any], field: str
) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session)

    response = await client.patch(
        f"/v1/admin/users/{user.id}", json=body, headers=await csrf(client)
    )

    assert_error(response, 422, "validation_error")
    assert [error["field"] for error in response.json()["errors"]] == [field]
    if isinstance(body[field], str) and body[field].strip():
        assert body[field] not in response.text


# --- Desactivar y reactivar -------------------------------------------------------


async def test_deactivate_and_reactivate(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)
    user = await make_user(db_session)
    old_version = user.token_version
    headers = await csrf(client)

    deactivated = await client.post(f"/v1/admin/users/{user.id}/deactivate", headers=headers)

    assert deactivated.status_code == 200
    body = deactivated.json()
    assert body["is_active"] is False
    assert body["deactivated_at"] is not None
    assert body["deactivated_by"] == {"id": str(admin.id), "full_name": admin.full_name}
    await db_session.refresh(user)
    assert user.token_version == old_version + 1

    reactivated = await client.post(f"/v1/admin/users/{user.id}/reactivate", headers=headers)

    assert reactivated.status_code == 200
    body = reactivated.json()
    assert body["is_active"] is True
    assert body["deactivated_at"] is None
    assert body["deactivated_by"] is None
    assert [e.action for e in await audit_of(db_session, user)] == [
        "user.deactivate",
        "user.reactivate",
    ]
    assert all(e.changes is None for e in await audit_of(db_session, user))


async def test_deactivate_closes_sessions_and_blocks_login(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session)
    old_version = user.token_version

    await client.post(f"/v1/admin/users/{user.id}/deactivate", headers=await csrf(client))

    assert await session_is_closed(client, user, old_version)
    login = await client.post(
        "/v1/auth/login",
        json={"email": user.email, "password": PASSWORD},
        headers=await csrf(client),
    )
    assert_error(login, 403, "account_disabled")


async def test_deactivate_and_reactivate_are_idempotent(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session)
    headers = await csrf(client)

    await client.post(f"/v1/admin/users/{user.id}/reactivate", headers=headers)
    await client.post(f"/v1/admin/users/{user.id}/deactivate", headers=headers)
    second = await client.post(f"/v1/admin/users/{user.id}/deactivate", headers=headers)

    assert second.status_code == 200
    assert [e.action for e in await audit_of(db_session, user)] == ["user.deactivate"]


async def test_cannot_deactivate_self(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)

    response = await client.post(
        f"/v1/admin/users/{admin.id}/deactivate", headers=await csrf(client)
    )

    assert_error(response, 400, "cannot_deactivate_self")


async def test_deactivate_another_admin(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    other_admin = await make_admin(db_session)

    response = await client.post(
        f"/v1/admin/users/{other_admin.id}/deactivate", headers=await csrf(client)
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is False


async def test_last_admin_cannot_be_deactivated(db_session: AsyncSession) -> None:
    # Igual que con el rol: por la API no se llega, pero la regla tiene que valer.
    actor = await make_admin(db_session, is_active=False, deactivated_at=datetime.now(UTC))
    last = await make_admin(db_session)
    await only_active_admin(db_session, last)

    with pytest.raises(AppError) as error:
        await admin_service.deactivate_user(db_session, actor, last)

    assert error.value.code == "last_admin"


# --- Contraseña temporal ----------------------------------------------------------


async def test_temporary_password(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)
    user = await make_user(db_session)
    old_version = user.token_version

    response = await client.post(
        f"/v1/admin/users/{user.id}/temp-password", headers=await csrf(client)
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    password = response.json()["temporary_password"]
    validate_password_strength(password)
    await db_session.refresh(user)
    assert user.hashed_password is not None
    assert verify_password(password, user.hashed_password)
    assert not verify_password(PASSWORD, user.hashed_password)
    assert user.must_change_password is True
    assert user.token_version == old_version + 1
    [entry] = await audit_of(db_session, user)
    assert entry.action == "user.temp_password"
    assert entry.admin_id == admin.id
    assert entry.changes is None
    assert await session_is_closed(client, user, old_version)


async def test_temporary_password_forces_a_change(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session)
    response = await client.post(
        f"/v1/admin/users/{user.id}/temp-password", headers=await csrf(client)
    )
    password = response.json()["temporary_password"]

    client.cookies.clear()
    login = await client.post(
        "/v1/auth/login",
        json={"email": user.email, "password": password},
        headers=await csrf(client),
    )

    assert login.status_code == 200
    assert login.json()["must_change_password"] is True


async def test_temporary_passwords_are_different() -> None:
    passwords = {admin_service.generate_temporary_password() for _ in range(50)}
    assert len(passwords) == 50
    for password in passwords:
        validate_password_strength(password)


async def test_temporary_password_google_only(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    user = await make_user(
        db_session, auth_provider="google", hashed_password=None, google_sub=uuid.uuid4().hex
    )

    response = await client.post(
        f"/v1/admin/users/{user.id}/temp-password", headers=await csrf(client)
    )

    assert_error(response, 400, "google_only_account")
    assert await audit_of(db_session, user) == []


async def test_cannot_reset_own_password(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)

    response = await client.post(
        f"/v1/admin/users/{admin.id}/temp-password", headers=await csrf(client)
    )

    assert_error(response, 400, "cannot_reset_own_password")
