"""Endpoints de autenticación y de la cuenta propia: /v1/auth/* y /v1/users/me*."""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.csrf import CSRF_COOKIE, CSRF_HEADER
from app.core.passwords import hash_password, verify_password
from app.core.rate_limit import auth_limiter
from app.core.session import SESSION_COOKIE, create_session_token
from app.db.session import get_db
from app.main import create_app
from app.models import User

PASSWORD = "clave-segura-123"
HASH = hash_password(PASSWORD)
TERMS = "2026-12"
SETTINGS = Settings(
    environment="local",
    registration_enabled=True,
    google_client_id="123-abc.apps.googleusercontent.com",
    terms_version=TERMS,
)

ClientFactory = Callable[..., AsyncClient]


@pytest.fixture(autouse=True)
def _reset_rate_limit() -> None:
    auth_limiter.reset()


@pytest.fixture
async def make_client(db_session: AsyncSession) -> AsyncIterator[ClientFactory]:
    clients: list[AsyncClient] = []

    def factory(settings: Settings = SETTINGS) -> AsyncClient:
        app = create_app(settings)

        async def override_db() -> AsyncIterator[AsyncSession]:
            yield db_session

        app.dependency_overrides[get_db] = override_db
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture
def client(make_client: ClientFactory) -> AsyncClient:
    return make_client()


async def csrf(client: AsyncClient) -> dict[str, str]:
    """Pide la cookie CSRF y devuelve el header que la repite, como hace el frontend."""
    response = await client.get("/v1/auth/csrf")
    assert response.status_code == 204
    return {CSRF_HEADER: client.cookies[CSRF_COOKIE]}


async def make_user(db: AsyncSession, **overrides: Any) -> User:
    data: dict[str, Any] = {
        "email": f"u-{uuid.uuid4().hex[:8]}@example.com",
        "full_name": "Ana Pérez",
        "auth_provider": "local",
        "hashed_password": HASH,
        "consent_accepted_at": datetime.now(UTC),
        "terms_version": TERMS,
    }
    data.update(overrides)
    user = User(**data)
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return user


def login_as(client: AsyncClient, user: User) -> None:
    client.cookies.set(SESSION_COOKIE, create_session_token(user.id, user.token_version, SETTINGS))


async def api_login(client: AsyncClient, user: User) -> None:
    """Login real por la API, para los tests que miran cómo cambia la cookie de sesión."""
    response = await client.post(
        "/v1/auth/login",
        json={"email": user.email, "password": PASSWORD},
        headers=await csrf(client),
    )
    assert response.status_code == 200


def register_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "full_name": "Ana Pérez",
        "email": f"ana-{uuid.uuid4().hex[:8]}@example.com",
        "password": PASSWORD,
        "accept_terms": True,
        "terms_version": TERMS,
    }
    body.update(overrides)
    return body


def assert_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert response.json()["message"]


USER_ME_FIELDS = {
    "id",
    "email",
    "full_name",
    "avatar_url",
    "role",
    "auth_provider",
    "has_password",
    "must_change_password",
    "consent_required",
}


# --- Config y CSRF ----------------------------------------------------------------


async def test_config(client: AsyncClient) -> None:
    response = await client.get("/v1/auth/config")

    assert response.status_code == 200
    assert response.json() == {
        "registration_enabled": True,
        "google_client_id": "123-abc.apps.googleusercontent.com",
        "terms_version": TERMS,
    }


async def test_csrf_sets_a_readable_cookie(client: AsyncClient) -> None:
    response = await client.get("/v1/auth/csrf")

    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["set-cookie"].startswith(f"{CSRF_COOKIE}=")


async def test_unsafe_methods_require_csrf(client: AsyncClient) -> None:
    response = await client.post("/v1/auth/login", json={"email": "a@b.com", "password": "x"})

    assert_error(response, 403, "csrf_failed")


# --- Registro ------------------------------------------------------------------------


async def test_register(client: AsyncClient) -> None:
    headers = await csrf(client)
    body = register_body(email="  Ana.Perez@Example.COM ", full_name="  Ana Pérez ")

    response = await client.post("/v1/auth/register", json=body, headers=headers)

    assert response.status_code == 201
    data = response.json()
    assert set(data) == USER_ME_FIELDS
    assert data["email"] == "ana.perez@example.com"
    assert data["full_name"] == "Ana Pérez"
    assert data["role"] == "user"
    assert data["auth_provider"] == "local"
    assert data["has_password"] is True
    assert data["must_change_password"] is False
    assert data["consent_required"] is False
    cookie = next(
        h for h in response.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE)
    )
    assert "httponly" in cookie.lower()
    # La sesión queda abierta.
    assert (await client.get("/v1/users/me")).json()["id"] == data["id"]


async def test_register_closed(make_client: ClientFactory) -> None:
    client = make_client(SETTINGS.model_copy(update={"registration_enabled": False}))
    headers = await csrf(client)

    response = await client.post("/v1/auth/register", json=register_body(), headers=headers)

    assert_error(response, 403, "registration_closed")


async def test_register_email_taken(client: AsyncClient, db_session: AsyncSession) -> None:
    await make_user(db_session, email="ana@example.com")
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/register", json=register_body(email="ANA@example.com"), headers=headers
    )

    assert_error(response, 409, "email_taken")


@pytest.mark.parametrize("password", ["corta1", "sinnumeroslarga", "1234567890", "ñ" * 36 + "1"])
async def test_register_weak_password(client: AsyncClient, password: str) -> None:
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/register", json=register_body(password=password), headers=headers
    )

    assert_error(response, 422, "weak_password")


@pytest.mark.parametrize(
    "overrides", [{"accept_terms": False}, {"terms_version": "2020-01"}], ids=["no", "old"]
)
async def test_register_requires_consent(client: AsyncClient, overrides: dict[str, Any]) -> None:
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/register", json=register_body(**overrides), headers=headers
    )

    assert_error(response, 422, "consent_required")


async def test_register_validation_never_echoes_values(client: AsyncClient) -> None:
    headers = await csrf(client)
    body = register_body(email="no-es-un-email", full_name="")

    response = await client.post("/v1/auth/register", json=body, headers=headers)

    assert_error(response, 422, "validation_error")
    assert {e["field"] for e in response.json()["errors"]} == {"email", "full_name"}
    assert "no-es-un-email" not in response.text
    assert PASSWORD not in response.text


async def test_register_rate_limit(client: AsyncClient) -> None:
    headers = await csrf(client)
    for _ in range(5):
        await client.post("/v1/auth/register", json=register_body(), headers=headers)

    response = await client.post("/v1/auth/register", json=register_body(), headers=headers)

    assert_error(response, 429, "too_many_attempts")


# --- Login -----------------------------------------------------------------------


async def test_login(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, email="ana@example.com")
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/login", json={"email": " ANA@example.com", "password": PASSWORD}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)
    assert set(response.json()) == USER_ME_FIELDS
    assert (await client.get("/v1/users/me")).status_code == 200


@pytest.mark.parametrize("case", ["unknown-email", "wrong-password"])
async def test_login_invalid_credentials(
    client: AsyncClient, db_session: AsyncSession, case: str
) -> None:
    await make_user(db_session, email="ana@example.com")
    email = "otra@example.com" if case == "unknown-email" else "ana@example.com"
    password = PASSWORD if case == "unknown-email" else "otra-clave-123"
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/login", json={"email": email, "password": password}, headers=headers
    )

    # El mismo error en los dos casos: el login no dice si el email existe.
    assert_error(response, 401, "invalid_credentials")
    assert SESSION_COOKIE not in client.cookies


async def test_login_google_only_account(client: AsyncClient, db_session: AsyncSession) -> None:
    await make_user(
        db_session,
        email="ana@example.com",
        auth_provider="google",
        hashed_password=None,
        google_sub="g-1",
    )
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/login", json={"email": "ana@example.com", "password": PASSWORD}, headers=headers
    )

    assert_error(response, 401, "use_google_login")


async def test_login_disabled_account(client: AsyncClient, db_session: AsyncSession) -> None:
    await make_user(
        db_session, email="ana@example.com", is_active=False, deactivated_at=datetime.now(UTC)
    )
    headers = await csrf(client)

    ok_password = await client.post(
        "/v1/auth/login", json={"email": "ana@example.com", "password": PASSWORD}, headers=headers
    )
    bad_password = await client.post(
        "/v1/auth/login",
        json={"email": "ana@example.com", "password": "otra-clave-123"},
        headers=headers,
    )

    assert_error(ok_password, 403, "account_disabled")
    # Sin la contraseña correcta no se revela que la cuenta existe y está desactivada.
    assert_error(bad_password, 401, "invalid_credentials")


async def test_login_rate_limit(client: AsyncClient) -> None:
    headers = await csrf(client)
    body = {"email": "ana@example.com", "password": "otra-clave-123"}
    for _ in range(5):
        await client.post("/v1/auth/login", json=body, headers=headers)

    response = await client.post("/v1/auth/login", json=body, headers=headers)

    assert_error(response, 429, "too_many_attempts")
    assert int(response.headers["retry-after"]) > 0


async def test_login_with_pending_consent(client: AsyncClient, db_session: AsyncSession) -> None:
    await make_user(
        db_session, email="ana@example.com", consent_accepted_at=None, terms_version=None
    )
    headers = await csrf(client)

    response = await client.post(
        "/v1/auth/login", json={"email": "ana@example.com", "password": PASSWORD}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["consent_required"] is True


# --- Logout ----------------------------------------------------------------------


async def test_logout(client: AsyncClient, db_session: AsyncSession) -> None:
    await api_login(client, await make_user(db_session))
    headers = await csrf(client)

    response = await client.post("/v1/auth/logout", headers=headers)

    assert response.status_code == 204
    cookie = next(
        h for h in response.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE)
    )
    assert "max-age=0" in cookie.lower()
    assert_error(await client.get("/v1/users/me"), 401, "not_authenticated")


async def test_logout_without_session(client: AsyncClient) -> None:
    headers = await csrf(client)

    assert (await client.post("/v1/auth/logout", headers=headers)).status_code == 204


# --- Mi cuenta -------------------------------------------------------------------


async def test_me_requires_session(client: AsyncClient) -> None:
    assert_error(await client.get("/v1/users/me"), 401, "not_authenticated")


async def test_me(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, email="ana@example.com", role="admin")
    login_as(client, user)

    response = await client.get("/v1/users/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(user.id),
        "email": "ana@example.com",
        "full_name": "Ana Pérez",
        "avatar_url": None,
        "role": "admin",
        "auth_provider": "local",
        "has_password": True,
        "must_change_password": False,
        "consent_required": False,
    }


async def test_me_works_with_pending_password(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    login_as(client, await make_user(db_session, must_change_password=True))

    response = await client.get("/v1/users/me")

    assert response.status_code == 200
    assert response.json()["must_change_password"] is True


async def test_me_flags_outdated_terms(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session, terms_version="2020-01"))

    assert (await client.get("/v1/users/me")).json()["consent_required"] is True


# --- Cambio de contraseña ----------------------------------------------------------


async def test_change_password(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, must_change_password=True)
    await api_login(client, user)
    old_token = client.cookies[SESSION_COOKIE]
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/password",
        json={"current_password": PASSWORD, "new_password": "nueva-clave-456"},
        headers=headers,
    )

    assert response.status_code == 204
    await db_session.refresh(user)
    assert user.hashed_password is not None
    assert verify_password("nueva-clave-456", user.hashed_password)
    assert user.must_change_password is False
    assert user.token_version == 1
    # Esta sesión sigue con la cookie nueva; la anterior ya no vale.
    assert client.cookies[SESSION_COOKIE] != old_token
    assert (await client.get("/v1/users/me")).status_code == 200
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, old_token)
    assert_error(await client.get("/v1/users/me"), 401, "not_authenticated")


async def test_change_password_google_only(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(
        client,
        await make_user(db_session, auth_provider="google", hashed_password=None, google_sub="g-2"),
    )
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/password",
        json={"current_password": PASSWORD, "new_password": "nueva-clave-456"},
        headers=headers,
    )

    assert_error(response, 400, "no_local_password")


async def test_change_password_wrong_current(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session))
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/password",
        json={"current_password": "otra-clave-123", "new_password": "nueva-clave-456"},
        headers=headers,
    )

    assert_error(response, 400, "wrong_password")


async def test_change_password_weak(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session))
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/password",
        json={"current_password": PASSWORD, "new_password": "corta"},
        headers=headers,
    )

    assert_error(response, 422, "weak_password")


async def test_change_password_requires_session(client: AsyncClient) -> None:
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/password",
        json={"current_password": PASSWORD, "new_password": "nueva-clave-456"},
        headers=headers,
    )

    assert_error(response, 401, "not_authenticated")


# --- Consentimiento --------------------------------------------------------------


async def test_accept_consent(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, consent_accepted_at=None, terms_version=None)
    login_as(client, user)
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/consent", json={"terms_version": TERMS}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["consent_required"] is False
    await db_session.refresh(user)
    assert user.consent_accepted_at is not None
    assert user.terms_version == TERMS


async def test_accept_consent_outdated_version(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    login_as(client, await make_user(db_session, consent_accepted_at=None, terms_version=None))
    headers = await csrf(client)

    response = await client.post(
        "/v1/users/me/consent", json={"terms_version": "2020-01"}, headers=headers
    )

    assert_error(response, 422, "consent_required")


async def test_accept_consent_validation(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session))
    headers = await csrf(client)

    response = await client.post("/v1/users/me/consent", json={}, headers=headers)

    assert_error(response, 422, "validation_error")
    assert response.json()["errors"] == [{"field": "terms_version", "type": "missing"}]


# --- Editar el perfil --------------------------------------------------------------

AVATAR = "https://lh3.googleusercontent.com/a/ana"


async def test_update_profile(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, email="ana@example.com")
    login_as(client, user)
    headers = await csrf(client)

    response = await client.patch(
        "/v1/users/me",
        json={"full_name": "  Ana María Pérez ", "avatar_url": AVATAR},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["full_name"] == "Ana María Pérez"
    assert response.json()["avatar_url"] == AVATAR
    await db_session.refresh(user)
    assert user.full_name == "Ana María Pérez"
    assert user.email == "ana@example.com"


async def test_update_profile_only_changes_what_is_sent(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    login_as(client, await make_user(db_session, avatar_url=AVATAR))
    headers = await csrf(client)

    response = await client.patch("/v1/users/me", json={"full_name": "Ana"}, headers=headers)

    assert response.json()["full_name"] == "Ana"
    assert response.json()["avatar_url"] == AVATAR


async def test_update_profile_removes_avatar(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session, avatar_url=AVATAR))
    headers = await csrf(client)

    response = await client.patch("/v1/users/me", json={"avatar_url": None}, headers=headers)

    assert response.status_code == 200
    assert response.json()["avatar_url"] is None
    assert response.json()["full_name"] == "Ana Pérez"


async def test_update_profile_ignores_fields_it_does_not_own(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session, email="ana@example.com")
    login_as(client, user)
    headers = await csrf(client)

    response = await client.patch(
        "/v1/users/me",
        json={"full_name": "Ana", "email": "otro@example.com", "role": "admin"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["email"] == "ana@example.com"
    assert response.json()["role"] == "user"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"full_name": ""}, "full_name"),
        ({"full_name": "   "}, "full_name"),
        ({"full_name": None}, "full_name"),
        ({"full_name": "a" * 256}, "full_name"),
        ({"avatar_url": "http://inseguro.com/a.png"}, "avatar_url"),
        ({"avatar_url": "javascript:alert(1)"}, "avatar_url"),
        ({"avatar_url": "https://x.com/" + "a" * 512}, "avatar_url"),
    ],
    ids=["empty", "blank", "null", "too-long", "http", "javascript", "url-too-long"],
)
async def test_update_profile_validation(
    client: AsyncClient, db_session: AsyncSession, body: dict[str, Any], field: str
) -> None:
    login_as(client, await make_user(db_session))
    headers = await csrf(client)

    response = await client.patch("/v1/users/me", json=body, headers=headers)

    assert_error(response, 422, "validation_error")
    assert [e["field"] for e in response.json()["errors"]] == [field]


async def test_update_profile_requires_session(client: AsyncClient) -> None:
    headers = await csrf(client)

    response = await client.patch("/v1/users/me", json={"full_name": "Ana"}, headers=headers)

    assert_error(response, 401, "not_authenticated")


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"consent_accepted_at": None, "terms_version": None}, "consent_required"),
        ({"must_change_password": True}, "password_change_required"),
    ],
)
async def test_update_profile_blocked_while_pending(
    client: AsyncClient, db_session: AsyncSession, overrides: dict[str, Any], code: str
) -> None:
    login_as(client, await make_user(db_session, **overrides))
    headers = await csrf(client)

    response = await client.patch("/v1/users/me", json={"full_name": "Ana"}, headers=headers)

    assert_error(response, 403, code)


async def test_update_profile_requires_csrf(client: AsyncClient, db_session: AsyncSession) -> None:
    login_as(client, await make_user(db_session))

    response = await client.patch("/v1/users/me", json={"full_name": "Ana"})

    assert_error(response, 403, "csrf_failed")
