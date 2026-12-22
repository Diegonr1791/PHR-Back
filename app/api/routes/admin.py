import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import AdminUser, DbSession
from app.core.csrf import require_csrf
from app.schemas.admin import (
    AdminUserDetail,
    AdminUserPage,
    AdminUserRow,
    AdminUserUpdateRequest,
    AuditPage,
    TemporaryPasswordResponse,
)
from app.services import admin as admin_service

router = APIRouter(prefix="/admin/users", tags=["admin"], dependencies=[Depends(require_csrf)])

Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.get("")
async def list_users(
    _: AdminUser,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=255)] = None,
    role: Literal["user", "admin"] | None = None,
    status: Literal["active", "inactive"] | None = None,
    page: Page = 1,
    page_size: PageSize = 20,
) -> AdminUserPage:
    """Busca por nombre o email y filtra por rol y estado. Solo datos de cuenta."""
    users, total = await admin_service.list_users(
        db, q=q, role=role, status_filter=status, page=page, page_size=page_size
    )
    return AdminUserPage(
        items=[AdminUserRow.model_validate(user) for user in users],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{user_id}")
async def get_user(user_id: uuid.UUID, _: AdminUser, db: DbSession) -> AdminUserDetail:
    user = await admin_service.get_user(db, user_id)
    return await admin_service.user_detail(db, user)


@router.get("/{user_id}/audit")
async def get_audit(
    user_id: uuid.UUID,
    _: AdminUser,
    db: DbSession,
    page: Page = 1,
    page_size: PageSize = 20,
) -> AuditPage:
    """Historial de lo que hicieron los admins sobre la cuenta."""
    user = await admin_service.get_user(db, user_id)
    entries, total = await admin_service.list_audit(db, user, page=page, page_size=page_size)
    return AuditPage(items=entries, total=total, page=page, page_size=page_size)


@router.patch("/{user_id}")
async def update_user(
    user_id: uuid.UUID, body: AdminUserUpdateRequest, admin: AdminUser, db: DbSession
) -> AdminUserDetail:
    """Edita nombre, email y rol. Un admin no puede cambiar su propio rol."""
    user = await admin_service.get_user(db, user_id)
    user = await admin_service.update_user(db, admin, user, body.model_dump(exclude_unset=True))
    return await admin_service.user_detail(db, user)


@router.post("/{user_id}/deactivate")
async def deactivate_user(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> AdminUserDetail:
    """Baja lógica: no se borra nada y las sesiones de la cuenta se cierran."""
    user = await admin_service.get_user(db, user_id)
    user = await admin_service.deactivate_user(db, admin, user)
    return await admin_service.user_detail(db, user)


@router.post("/{user_id}/reactivate")
async def reactivate_user(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> AdminUserDetail:
    user = await admin_service.get_user(db, user_id)
    user = await admin_service.reactivate_user(db, admin, user)
    return await admin_service.user_detail(db, user)


@router.post("/{user_id}/temp-password")
async def set_temporary_password(
    user_id: uuid.UUID, admin: AdminUser, db: DbSession, response: Response
) -> TemporaryPasswordResponse:
    """Devuelve la contraseña temporal una sola vez. Ni el navegador ni un proxy la guardan."""
    user = await admin_service.get_user(db, user_id)
    password = await admin_service.set_temporary_password(db, admin, user)
    response.headers["Cache-Control"] = "no-store"
    return TemporaryPasswordResponse(temporary_password=password)
