"""Cookie de sesión, CSRF, límite de intentos, dependencias de usuario actual y formato de errores.

Los endpoints reales llegan en el próximo paso; acá unas rutas de prueba usan las dependencias.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from fastapi import APIRouter, Depends, FastAPI, Response
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AdminUser, AnyUser, CurrentUser
from app.core.config import Settings
from app.core.csrf import CSRF_COOKIE, CSRF_HEADER, issue_csrf_cookie, require_csrf
from app.core.passwords import hash_password
from app.core.rate_limit import RateLimiter, rate_limit
from app.core.session import (
    SESSION_COOKIE,
    create_session_token,
    decode_session_token,
    set_session_cookie,
)
from app.db.session import get_db
from app.main import create_app
from app.models import User

SECRET = "z" * 40
SETTINGS = Settings(environment="local")
HASH = hash_password("clave-segura-123")


class Payload(BaseModel):
    name: str


def build_app(db_session: AsyncSession, limiter: RateLimiter) -> FastAPI:
    app = create_app(SETTINGS)
    router = APIRouter(prefix="/probe", dependencies=[Depends(require_csrf)])

    @router.get("/any")
    async def any_user(user: AnyUser) -> dict[str, str]:
        return {"id": str(user.id)}

    @router.get("/ready")
    async def ready_user(user: CurrentUser) -> dict[str, str]:
        return {"id": str(user.id)}

    @router.get("/admin")
    async def admin_user(user: AdminUser) -> dict[str, str]:
        return {"id": str(user.id)}

    @router.get("/csrf")
    async def csrf(response: Response) -> dict[str, str]:
        return {"token": issue_csrf_cookie(response, SETTINGS)}

    @router.post("/write")
    async def write(payload: Payload) -> dict[str, str]:
        return {"name": payload.name}

    @router.post("/limited", dependencies=[Depends(rate_limit(limiter, "probe"))])
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_db
    return app


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app = build_app(db_session, RateLimiter(limit=5, window_seconds=60))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def make_user(db: AsyncSession, **overrides: Any) -> User:
    data: dict[str, Any] = {
        "email": f"u-{uuid.uuid4().hex[:8]}@example.com",
        "full_name": "Ana",
        "auth_provider": "local",
        "hashed_password": HASH,
        "consent_accepted_at": datetime.now(UTC),
        "terms_version": "2026-12",
    }
    data.update(overrides)
    user = User(**data)
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return user


def login_as(client: AsyncClient, user: User) -> None:
    client.cookies.set(SESSION_COOKIE, create_session_token(user.id, user.token_version, SETTINGS))


# --- Token de sesión ---------------------------------------------------------------


def test_token_round_trip() -> None:
    user_id = uuid.uuid4()
    claims = decode_session_token(create_session_token(user_id, 3, SETTINGS), SETTINGS)

    assert claims is not None
    assert claims.user_id == user_id
    assert claims.token_version == 3


def test_token_only_carries_sub_and_tv() -> None:
    token = create_session_token(uuid.uuid4(), 0, SETTINGS)
    payload = jwt.decode(token, options={"verify_signature": False})

    assert set(payload) == {"sub", "tv", "iat", "exp"}


@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        jwt.encode({"sub": str(uuid.uuid4()), "tv": 0, "exp": 9999999999}, "o" * 40),
        jwt.encode(
            {"sub": str(uuid.uuid4()), "tv": 0, "exp": datetime.now(UTC) - timedelta(seconds=1)},
            SETTINGS.session_secret,
        ),
        jwt.encode({"sub": "not-a-uuid", "tv": 0, "exp": 9999999999}, SETTINGS.session_secret),
        jwt.encode({"sub": str(uuid.uuid4()), "exp": 9999999999}, SETTINGS.session_secret),
    ],
    ids=["garbage", "wrong-secret", "expired", "bad-sub", "missing-tv"],
)
def test_invalid_tokens_are_rejected(token: str) -> None:
    assert decode_session_token(token, SETTINGS) is None


def test_session_cookie_attributes() -> None:
    staging = Settings(environment="staging", proxy_secret=SECRET, jwt_secret=SECRET)
    response = Response()
    set_session_cookie(response, "token", staging)
    header = response.headers["set-cookie"].lower()

    assert header.startswith(f"{SESSION_COOKIE}=token")
    for attribute in ("httponly", "secure", "samesite=lax", "path=/", "max-age=604800"):
        assert attribute in header
    assert "domain" not in header


# --- Usuario actual ----------------------------------------------------------------


async def test_without_cookie_is_not_authenticated(client: AsyncClient) -> None:
    response = await client.get("/probe/any")

    assert response.status_code == 401
    assert response.json() == {
        "code": "not_authenticated",
        "message": "Tu sesión expiró. Volvé a ingresar.",
    }


async def test_valid_session(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    login_as(client, user)

    response = await client.get("/probe/ready")

    assert response.status_code == 200
    assert response.json() == {"id": str(user.id)}


async def test_old_token_version_is_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    login_as(client, user)
    user.token_version += 1  # p. ej., cambió la contraseña en otro lado
    await db_session.flush()

    response = await client.get("/probe/any")

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


async def test_inactive_user_is_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, is_active=False, deactivated_at=datetime.now(UTC))
    login_as(client, user)

    response = await client.get("/probe/any")

    assert response.status_code == 401


async def test_unknown_user_is_rejected(client: AsyncClient) -> None:
    client.cookies.set(SESSION_COOKIE, create_session_token(uuid.uuid4(), 0, SETTINGS))

    response = await client.get("/probe/any")

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"consent_accepted_at": None, "terms_version": None}, "consent_required"),
        ({"must_change_password": True}, "password_change_required"),
    ],
)
async def test_pending_accounts(
    client: AsyncClient, db_session: AsyncSession, overrides: dict[str, Any], code: str
) -> None:
    user = await make_user(db_session, **overrides)
    login_as(client, user)

    ready = await client.get("/probe/ready")
    any_ = await client.get("/probe/any")

    assert ready.status_code == 403
    assert ready.json()["code"] == code
    assert any_.status_code == 200  # /users/me y similares siguen funcionando


async def test_admin_only(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    login_as(client, user)
    assert (await client.get("/probe/admin")).json()["code"] == "forbidden"

    admin = await make_user(db_session, role="admin")
    login_as(client, admin)
    assert (await client.get("/probe/admin")).status_code == 200


# --- CSRF ------------------------------------------------------------------------


async def test_csrf_cookie_is_readable_by_javascript(client: AsyncClient) -> None:
    response = await client.get("/probe/csrf")
    header = response.headers["set-cookie"].lower()

    assert header.startswith(f"{CSRF_COOKIE}=")
    assert "httponly" not in header
    assert "samesite=lax" in header


async def test_csrf_round_trip(client: AsyncClient) -> None:
    token = (await client.get("/probe/csrf")).json()["token"]

    response = await client.post("/probe/write", json={"name": "x"}, headers={CSRF_HEADER: token})

    assert response.status_code == 200


@pytest.mark.parametrize("case", ["no-cookie-no-header", "no-header", "mismatch"])
async def test_csrf_failures(client: AsyncClient, case: str) -> None:
    headers = {}
    if case != "no-cookie-no-header":
        await client.get("/probe/csrf")
    if case == "mismatch":
        headers[CSRF_HEADER] = "forged"

    response = await client.post("/probe/write", json={"name": "x"}, headers=headers)

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"


async def test_safe_methods_skip_csrf(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session))

    assert (await client.get("/probe/ready")).status_code == 200


# --- Límite de intentos ------------------------------------------------------------------


def test_rate_limiter_window() -> None:
    limiter = RateLimiter(limit=2, window_seconds=60)

    assert limiter.hit("ip", now=0) is None
    assert limiter.hit("ip", now=10) is None
    assert limiter.hit("ip", now=20) == 40  # el intento más viejo vence en t=60
    assert limiter.hit("other-ip", now=20) is None
    assert limiter.hit("ip", now=60) is None


async def test_sixth_attempt_in_a_minute_is_blocked(client: AsyncClient) -> None:
    token = (await client.get("/probe/csrf")).json()["token"]
    headers = {CSRF_HEADER: token}

    statuses = [
        (await client.post("/probe/limited", headers=headers)).status_code for _ in range(6)
    ]
    blocked = await client.post("/probe/limited", headers=headers)

    assert statuses == [200] * 5 + [429]
    assert blocked.json()["code"] == "too_many_attempts"
    assert 1 <= int(blocked.headers["retry-after"]) <= 60


# --- Formato de errores ----------------------------------------------------------------


async def test_unknown_route_uses_the_error_format(client: AsyncClient) -> None:
    response = await client.get("/no-such-route")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_validation_errors_never_echo_values(client: AsyncClient) -> None:
    token = (await client.get("/probe/csrf")).json()["token"]

    response = await client.post(
        "/probe/write", json={"name": 123, "secret": "x"}, headers={CSRF_HEADER: token}
    )
    body = response.json()

    assert response.status_code == 422
    assert body["code"] == "validation_error"
    assert body["errors"] == [{"field": "name", "type": "string_type"}]
    assert "123" not in response.text
