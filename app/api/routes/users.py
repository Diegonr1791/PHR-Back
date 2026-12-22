from fastapi import APIRouter, Depends, Response, status

from app.api.deps import AnyUser, CurrentUser, DbSession, SettingsDep
from app.core.csrf import require_csrf
from app.core.session import create_session_token, set_session_cookie
from app.schemas.users import ConsentRequest, PasswordChangeRequest, ProfileUpdateRequest, UserMe
from app.services import auth as auth_service
from app.services import users as users_service

router = APIRouter(prefix="/users", tags=["users"], dependencies=[Depends(require_csrf)])


@router.get("/me")
async def get_me(user: AnyUser, settings: SettingsDep) -> UserMe:
    """La cuenta del usuario logueado, aunque tenga algo pendiente."""
    return UserMe.from_user(user, settings.terms_version)


@router.patch("/me")
async def update_me(
    body: ProfileUpdateRequest, user: CurrentUser, db: DbSession, settings: SettingsDep
) -> UserMe:
    """Edita el nombre o el avatar. El email y el rol solo los cambia un admin."""
    user = await users_service.update_profile(db, user, body.model_dump(exclude_unset=True))
    return UserMe.from_user(user, settings.terms_version)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeRequest,
    user: AnyUser,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
) -> None:
    """Cambia la contraseña. Las demás sesiones se cortan y esta recibe una cookie nueva."""
    user = await auth_service.change_password(
        db, user, current_password=body.current_password, new_password=body.new_password
    )
    set_session_cookie(
        response, create_session_token(user.id, user.token_version, settings), settings
    )


@router.post("/me/consent")
async def accept_consent(
    body: ConsentRequest, user: AnyUser, db: DbSession, settings: SettingsDep
) -> UserMe:
    user = await auth_service.accept_consent(
        db, user, terms_version=body.terms_version, settings=settings
    )
    return UserMe.from_user(user, settings.terms_version)
