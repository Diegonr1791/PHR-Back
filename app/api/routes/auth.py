from fastapi import APIRouter, Depends, Response, status

from app.api.deps import DbSession, GoogleVerifierDep, SettingsDep
from app.core.csrf import issue_csrf_cookie, require_csrf
from app.core.rate_limit import auth_limiter, rate_limit
from app.core.session import clear_session_cookie, create_session_token, set_session_cookie
from app.schemas.auth import AuthConfig, GoogleLoginRequest, LoginRequest, RegisterRequest
from app.schemas.users import UserMe
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(require_csrf)])


@router.get("/config")
async def get_config(settings: SettingsDep) -> AuthConfig:
    """Lo que el frontend necesita antes del login: registro abierto, Google y términos."""
    return AuthConfig(
        registration_enabled=settings.registration_enabled,
        google_client_id=settings.google_client_id,
        terms_version=settings.terms_version,
    )


@router.get("/csrf", status_code=status.HTTP_204_NO_CONTENT)
async def get_csrf(response: Response, settings: SettingsDep) -> None:
    """Pone la cookie `csrf_token`. El frontend la llama al arrancar."""
    issue_csrf_cookie(response, settings)


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit(auth_limiter, "register"))],
)
async def register(
    body: RegisterRequest, response: Response, db: DbSession, settings: SettingsDep
) -> UserMe:
    user = await auth_service.register(
        db,
        full_name=body.full_name,
        email=body.email,
        password=body.password,
        accept_terms=body.accept_terms,
        terms_version=body.terms_version,
        settings=settings,
    )
    set_session_cookie(
        response, create_session_token(user.id, user.token_version, settings), settings
    )
    return UserMe.from_user(user, settings.terms_version)


@router.post("/login", dependencies=[Depends(rate_limit(auth_limiter, "login"))])
async def login(
    body: LoginRequest, response: Response, db: DbSession, settings: SettingsDep
) -> UserMe:
    user = await auth_service.authenticate(db, email=body.email, password=body.password)
    set_session_cookie(
        response, create_session_token(user.id, user.token_version, settings), settings
    )
    return UserMe.from_user(user, settings.terms_version)


@router.post("/google", dependencies=[Depends(rate_limit(auth_limiter, "google"))])
async def google_login(
    body: GoogleLoginRequest,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
    verify_google: GoogleVerifierDep,
) -> UserMe:
    identity = await verify_google(body.id_token)
    user = await auth_service.google_login(
        db,
        identity,
        accept_terms=body.accept_terms,
        terms_version=body.terms_version,
        settings=settings,
    )
    set_session_cookie(
        response, create_session_token(user.id, user.token_version, settings), settings
    )
    return UserMe.from_user(user, settings.terms_version)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, settings: SettingsDep) -> None:
    """Borra la cookie de sesión. Responde 204 aunque no hubiera sesión."""
    clear_session_cookie(response, settings)
