"""Consultas de administración: /v1/admin/users, su detalle y su historial."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.main import create_app
from app.models import AdminAuditLog, User
from tests.test_auth import SETTINGS, assert_error, login_as, make_user

ROW_FIELDS = {
    "id",
    "full_name",
    "email",
    "auth_provider",
    "role",
    "is_active",
    "created_at",
    "studies_count",
}
DETAIL_FIELDS = ROW_FIELDS | {
    "avatar_url",
    "has_password",
    "must_change_password",
    "consent_accepted_at",
    "terms_version",
    "deactivated_at",
    "deactivated_by",
}


@pytest.fixture(name="client")
async def admin_client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """Cliente con la base del test. Otros módulos lo importan como `admin_client`."""
    app = create_app(SETTINGS)

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


def tag() -> str:
    """Marca única para que cada test busque solo los usuarios que creó."""
    return uuid.uuid4().hex[:10]


async def make_admin(db: AsyncSession, **overrides: Any) -> User:
    return await make_user(db, role="admin", full_name="Admin Principal", **overrides)


async def as_admin(client: AsyncClient, db: AsyncSession) -> User:
    admin = await make_admin(db)
    login_as(client, admin)
    return admin


async def make_tagged(db: AsyncSession, marker: str, name: str, **overrides: Any) -> User:
    return await make_user(
        db,
        full_name=f"{name} {marker}",
        email=f"{marker}-{uuid.uuid4().hex[:6]}@example.com",
        **overrides,
    )


# --- Permisos ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/v1/admin/users", f"/v1/admin/users/{uuid.uuid4()}", f"/v1/admin/users/{uuid.uuid4()}/audit"],
)
async def test_requires_session(client: AsyncClient, path: str) -> None:
    assert_error(await client.get(path), 401, "not_authenticated")


@pytest.mark.parametrize(
    "path",
    ["/v1/admin/users", f"/v1/admin/users/{uuid.uuid4()}", f"/v1/admin/users/{uuid.uuid4()}/audit"],
)
async def test_requires_admin(client: AsyncClient, db_session: AsyncSession, path: str) -> None:
    login_as(client, await make_user(db_session))
    assert_error(await client.get(path), 403, "forbidden")


async def test_admin_with_pending_password_is_blocked(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    login_as(client, await make_admin(db_session, must_change_password=True))
    assert_error(await client.get("/v1/admin/users"), 403, "password_change_required")


async def test_admin_with_pending_consent_is_blocked(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    login_as(client, await make_admin(db_session, consent_accepted_at=None, terms_version=None))
    assert_error(await client.get("/v1/admin/users"), 403, "consent_required")


# --- Listado ----------------------------------------------------------------------


async def test_list_users(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    marker = tag()
    old = await make_tagged(db_session, marker, "Vieja")
    new = await make_tagged(db_session, marker, "Nueva", auth_provider="both", google_sub="g-1")
    old.created_at = datetime.now(UTC) - timedelta(days=3)
    await db_session.flush()

    response = await client.get("/v1/admin/users", params={"q": marker})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert [item["id"] for item in body["items"]] == [str(new.id), str(old.id)]
    row = body["items"][0]
    assert set(row) == ROW_FIELDS
    assert row["auth_provider"] == "both"
    assert row["is_active"] is True
    assert row["studies_count"] == 0


async def test_list_never_exposes_secrets(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    marker = tag()
    await make_tagged(db_session, marker, "Ana")

    text = (await client.get("/v1/admin/users", params={"q": marker})).text

    assert "hashed_password" not in text
    assert "google_sub" not in text
    assert "token_version" not in text


async def test_search_by_name_or_email_ignores_case(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    marker = tag()
    ana = await make_user(db_session, full_name=f"Ana Zamora {marker}")
    luis = await make_user(db_session, full_name="Luis", email=f"luis-{marker}@example.com")

    by_name = await client.get("/v1/admin/users", params={"q": f"zAmOrA {marker}"})
    by_email = await client.get("/v1/admin/users", params={"q": f"LUIS-{marker}"})

    assert [i["id"] for i in by_name.json()["items"]] == [str(ana.id)]
    assert [i["id"] for i in by_email.json()["items"]] == [str(luis.id)]


async def test_search_treats_wildcards_literally(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await as_admin(client, db_session)
    marker = tag()
    await make_tagged(db_session, marker, "Ana")

    response = await client.get("/v1/admin/users", params={"q": f"{marker[:4]}%{marker[5:]}"})

    assert response.json()["total"] == 0


async def test_filter_by_role_and_status(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)
    marker = tag()
    active_user = await make_tagged(db_session, marker, "Activa")
    inactive_user = await make_tagged(
        db_session,
        marker,
        "Inactiva",
        is_active=False,
        deactivated_at=datetime.now(UTC),
        deactivated_by=admin.id,
    )
    other_admin = await make_tagged(db_session, marker, "Admin", role="admin")

    async def ids(**params: str) -> set[str]:
        response = await client.get("/v1/admin/users", params={"q": marker, **params})
        assert response.status_code == 200
        return {item["id"] for item in response.json()["items"]}

    assert await ids(role="admin") == {str(other_admin.id)}
    assert await ids(role="user") == {str(active_user.id), str(inactive_user.id)}
    assert await ids(status="inactive") == {str(inactive_user.id)}
    assert await ids(status="active", role="user") == {str(active_user.id)}


async def test_pagination(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    marker = tag()
    for index in range(5):
        user = await make_tagged(db_session, marker, f"Persona {index}")
        user.created_at = datetime.now(UTC) - timedelta(hours=index)
    await db_session.flush()

    first = (await client.get("/v1/admin/users", params={"q": marker, "page_size": 2})).json()
    last = (
        await client.get("/v1/admin/users", params={"q": marker, "page_size": 2, "page": 3})
    ).json()

    assert first["total"] == 5
    assert [i["full_name"] for i in first["items"]] == [
        f"Persona 0 {marker}",
        f"Persona 1 {marker}",
    ]
    assert [i["full_name"] for i in last["items"]] == [f"Persona 4 {marker}"]
    assert last["page"] == 3


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"role": "superadmin"}, "role"),
        ({"status": "deleted"}, "status"),
        ({"page": "0"}, "page"),
        ({"page_size": "101"}, "page_size"),
        ({"q": "x" * 256}, "q"),
    ],
)
async def test_list_validation(
    client: AsyncClient, db_session: AsyncSession, params: dict[str, str], field: str
) -> None:
    await as_admin(client, db_session)

    response = await client.get("/v1/admin/users", params=params)

    assert_error(response, 422, "validation_error")
    assert [error["field"] for error in response.json()["errors"]] == [field]
    assert params[field] not in response.text


# --- Detalle ----------------------------------------------------------------------


async def test_user_detail(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    user = await make_user(
        db_session,
        avatar_url="https://fotos.example.com/a.jpg",
        must_change_password=True,
    )

    response = await client.get(f"/v1/admin/users/{user.id}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == DETAIL_FIELDS
    assert body["email"] == user.email
    assert body["has_password"] is True
    assert body["must_change_password"] is True
    assert body["terms_version"] == "2026-12"
    assert body["consent_accepted_at"] is not None
    assert body["deactivated_at"] is None
    assert body["deactivated_by"] is None
    assert "hashed_password" not in response.text


async def test_detail_of_deactivated_user_names_the_admin(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin = await as_admin(client, db_session)
    user = await make_user(
        db_session, is_active=False, deactivated_at=datetime.now(UTC), deactivated_by=admin.id
    )

    body = (await client.get(f"/v1/admin/users/{user.id}")).json()

    assert body["is_active"] is False
    assert body["deactivated_at"] is not None
    assert body["deactivated_by"] == {"id": str(admin.id), "full_name": "Admin Principal"}


async def test_detail_not_found(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    assert_error(await client.get(f"/v1/admin/users/{uuid.uuid4()}"), 404, "user_not_found")


async def test_detail_invalid_id(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    response = await client.get("/v1/admin/users/no-es-un-id")
    assert_error(response, 422, "validation_error")
    assert response.json()["errors"][0]["field"] == "user_id"


# --- Historial --------------------------------------------------------------------


async def add_audit(
    db: AsyncSession,
    admin: User | None,
    target: User,
    action: str,
    minutes_ago: int,
    **changes: Any,
) -> AdminAuditLog:
    entry = AdminAuditLog(
        admin_id=admin.id if admin else None,
        target_user_id=target.id,
        action=action,
        changes=changes or None,
        created_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
    )
    db.add(entry)
    await db.flush()
    return entry


async def test_audit(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)
    user = await make_user(db_session)
    other = await make_user(db_session)
    await add_audit(
        db_session, admin, user, "user.update", 30, email={"old": "a@x.com", "new": "b@x.com"}
    )
    await add_audit(db_session, admin, user, "user.deactivate", 20)
    await add_audit(db_session, None, user, "user.reactivate", 10)
    await add_audit(db_session, admin, other, "user.deactivate", 5)

    response = await client.get(f"/v1/admin/users/{user.id}/audit")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert [item["action"] for item in body["items"]] == [
        "user.reactivate",
        "user.deactivate",
        "user.update",
    ]
    assert body["items"][0]["admin"] is None
    assert body["items"][1]["admin"] == {"id": str(admin.id), "full_name": "Admin Principal"}
    assert body["items"][2]["changes"] == {"email": {"old": "a@x.com", "new": "b@x.com"}}
    assert body["items"][1]["changes"] is None


async def test_audit_pagination(client: AsyncClient, db_session: AsyncSession) -> None:
    admin = await as_admin(client, db_session)
    user = await make_user(db_session)
    for minutes in range(3):
        await add_audit(db_session, admin, user, "user.temp_password", minutes)

    body = (
        await client.get(f"/v1/admin/users/{user.id}/audit", params={"page": 2, "page_size": 2})
    ).json()

    assert body["total"] == 3
    assert len(body["items"]) == 1
    assert body["page"] == 2


async def test_audit_empty(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    user = await make_user(db_session)

    body = (await client.get(f"/v1/admin/users/{user.id}/audit")).json()

    assert body == {"items": [], "total": 0, "page": 1, "page_size": 20}


async def test_audit_not_found(client: AsyncClient, db_session: AsyncSession) -> None:
    await as_admin(client, db_session)
    assert_error(await client.get(f"/v1/admin/users/{uuid.uuid4()}/audit"), 404, "user_not_found")
