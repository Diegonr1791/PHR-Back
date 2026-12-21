"""POST /v1/auth/google: ingreso, vinculación y alta con un verificador de Google falso."""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from google.oauth2 import id_token
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import _google_verifier
from app.core.config import Settings
from app.core.google import GoogleIdentity, GoogleVerifier, get_google_verifier
from app.core.rate_limit import auth_limiter
from app.core.session import SESSION_COOKIE
from app.db.session import get_db
from app.main import create_app
from app.models import User
from tests.test_auth import PASSWORD, SETTINGS, TERMS, USER_ME_FIELDS, assert_error, csrf, make_user

IDENTITY = GoogleIdentity(
    sub="google-sub-1",
    email="Ana.Perez@gmail.com",
    full_name="Ana Pérez",
    avatar_url="https://lh3.googleusercontent.com/a/ana",
)
# El verificador falso acepta solo este token y devuelve IDENTITY.
VALID_TOKEN = "valid-google-token"

ClientFactory = Callable[..., AsyncClient]


async def fake_verifier(token: str) -> GoogleIdentity | None:
    return IDENTITY if token == VALID_TOKEN else None


@pytest.fixture(autouse=True)
def _reset_rate_limit() -> None:
    auth_limiter.reset()


@pytest.fixture
async def make_client(db_session: AsyncSession) -> AsyncIterator[ClientFactory]:
    clients: list[AsyncClient] = []

    def factory(
        settings: Settings = SETTINGS, verifier: GoogleVerifier = fake_verifier
    ) -> AsyncClient:
        app = create_app(settings)

        async def override_db() -> AsyncIterator[AsyncSession]:
            yield db_session

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[_google_verifier] = lambda: verifier
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture
def client(make_client: ClientFactory) -> AsyncClient:
    return make_client()


async def google_login(client: AsyncClient, **body: Any) -> Any:
    payload = {"id_token": VALID_TOKEN, **body}
    return await client.post("/v1/auth/google", json=payload, headers=await csrf(client))


async def user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


# --- Alta nueva ---------------------------------------------------------------------


async def test_first_login_creates_the_account(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    response = await google_login(client, accept_terms=True, terms_version=TERMS)

    assert response.status_code == 200
    data = response.json()
    assert set(data) == USER_ME_FIELDS
    assert data["email"] == "ana.perez@gmail.com"
    assert data["full_name"] == "Ana Pérez"
    assert data["avatar_url"] == IDENTITY.avatar_url
    assert data["auth_provider"] == "google"
    assert data["has_password"] is False
    assert data["consent_required"] is False
    assert SESSION_COOKIE in client.cookies
    user = await user_by_email(db_session, "ana.perez@gmail.com")
    assert user is not None
    assert user.google_sub == IDENTITY.sub
    assert user.hashed_password is None
    assert user.terms_version == TERMS


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"accept_terms": False, "terms_version": TERMS},
        {"accept_terms": True, "terms_version": "2020-01"},
    ],
    ids=["missing", "not-accepted", "old-version"],
)
async def test_first_login_requires_consent(
    client: AsyncClient, db_session: AsyncSession, body: dict[str, Any]
) -> None:
    response = await google_login(client, **body)

    assert_error(response, 428, "consent_required")
    assert await user_by_email(db_session, "ana.perez@gmail.com") is None
    assert SESSION_COOKIE not in client.cookies


async def test_first_login_with_registration_closed(make_client: ClientFactory) -> None:
    client = make_client(SETTINGS.model_copy(update={"registration_enabled": False}))

    response = await google_login(client, accept_terms=True, terms_version=TERMS)

    assert_error(response, 403, "registration_closed")


# --- Cuenta existente ---------------------------------------------------------------


async def test_login_with_linked_google_account(
    make_client: ClientFactory, db_session: AsyncSession
) -> None:
    user = await make_user(
        db_session,
        email="otro-email@example.com",
        auth_provider="google",
        hashed_password=None,
        google_sub=IDENTITY.sub,
    )
    # Con el registro cerrado, una cuenta que ya existe igual puede entrar.
    client = make_client(SETTINGS.model_copy(update={"registration_enabled": False}))

    response = await google_login(client)

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)


async def test_links_an_existing_local_account(
    make_client: ClientFactory, db_session: AsyncSession
) -> None:
    user = await make_user(db_session, email="ana.perez@gmail.com")
    client = make_client(SETTINGS.model_copy(update={"registration_enabled": False}))

    response = await google_login(client)

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)
    assert response.json()["auth_provider"] == "both"
    assert response.json()["has_password"] is True
    await db_session.refresh(user)
    assert user.google_sub == IDENTITY.sub
    assert user.avatar_url == IDENTITY.avatar_url
    # La contraseña sigue sirviendo.
    login = await client.post(
        "/v1/auth/login",
        json={"email": "ana.perez@gmail.com", "password": PASSWORD},
        headers=await csrf(client),
    )
    assert login.status_code == 200


async def test_existing_account_with_pending_consent(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await make_user(
        db_session, email="ana.perez@gmail.com", consent_accepted_at=None, terms_version=None
    )

    response = await google_login(client)

    # Entra igual; el frontend ve consent_required y muestra la pantalla de consentimiento.
    assert response.status_code == 200
    assert response.json()["consent_required"] is True


async def test_email_linked_to_another_google_account(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(
        db_session,
        email="ana.perez@gmail.com",
        auth_provider="google",
        hashed_password=None,
        google_sub="otro-google-sub",
    )

    response = await google_login(client)

    assert_error(response, 401, "invalid_google_token")
    await db_session.refresh(user)
    assert user.google_sub == "otro-google-sub"


@pytest.mark.parametrize("linked", [True, False], ids=["by-google-sub", "by-email"])
async def test_disabled_account(
    client: AsyncClient, db_session: AsyncSession, linked: bool
) -> None:
    extra: dict[str, Any] = (
        {"auth_provider": "google", "hashed_password": None, "google_sub": IDENTITY.sub}
        if linked
        else {}
    )
    user = await make_user(
        db_session,
        email="ana.perez@gmail.com",
        is_active=False,
        deactivated_at=datetime.now(UTC),
        **extra,
    )

    response = await google_login(client)

    assert_error(response, 403, "account_disabled")
    await db_session.refresh(user)
    # Una cuenta desactivada no se vincula.
    assert user.google_sub == (IDENTITY.sub if linked else None)


# --- Token y protecciones -----------------------------------------------------------


async def test_invalid_token(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/auth/google", json={"id_token": "forged"}, headers=await csrf(client)
    )

    assert_error(response, 401, "invalid_google_token")


async def test_requires_csrf(client: AsyncClient) -> None:
    response = await client.post("/v1/auth/google", json={"id_token": VALID_TOKEN})

    assert_error(response, 403, "csrf_failed")


async def test_rate_limit(client: AsyncClient) -> None:
    headers = await csrf(client)
    for _ in range(5):
        await client.post("/v1/auth/google", json={"id_token": "forged"}, headers=headers)

    response = await client.post("/v1/auth/google", json={"id_token": "forged"}, headers=headers)

    assert_error(response, 429, "too_many_attempts")


async def test_validation(client: AsyncClient) -> None:
    response = await client.post("/v1/auth/google", json={}, headers=await csrf(client))

    assert_error(response, 422, "validation_error")
    assert response.json()["errors"] == [{"field": "id_token", "type": "missing"}]


# --- Verificador real ----------------------------------------------------------------


async def test_real_verifier_rejects_everything_without_client_id() -> None:
    verify = get_google_verifier(Settings(environment="local", google_client_id=None))

    assert await verify("cualquier-token") is None


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        (
            {"sub": "1", "email": "a@gmail.com", "email_verified": True, "name": "Ana"},
            GoogleIdentity(sub="1", email="a@gmail.com", full_name="Ana", avatar_url=None),
        ),
        ({"sub": "1", "email": "a@gmail.com", "email_verified": False}, None),
        ({"sub": "1", "email_verified": True}, None),
        (ValueError("Token expired"), None),
    ],
    ids=["valid", "email-not-verified", "no-email", "invalid-signature"],
)
async def test_real_verifier_maps_google_claims(
    monkeypatch: pytest.MonkeyPatch, claims: dict[str, Any] | Exception, expected: Any
) -> None:
    # Se reemplaza la llamada a google-auth para no depender de la red en los tests.
    def fake_verify(token: str, request: Any, audience: str, **_: Any) -> dict[str, Any]:
        assert audience == SETTINGS.google_client_id
        if isinstance(claims, Exception):
            raise claims
        return claims

    monkeypatch.setattr(id_token, "verify_oauth2_token", fake_verify)

    assert await get_google_verifier(SETTINGS)("token") == expected
