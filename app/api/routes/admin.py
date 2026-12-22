import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import AdminUser, DbSession
from app.core.csrf import require_csrf
from app.schemas.admin import AdminUserDetail, AdminUserPage, AdminUserRow, AuditPage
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
