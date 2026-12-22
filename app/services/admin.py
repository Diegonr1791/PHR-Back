"""Consultas del panel de administración. La lógica de las acciones llega en el paso siguiente."""

import uuid
from typing import Literal

from fastapi import status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError
from app.models import AdminAuditLog, User
from app.schemas.admin import AdminUserDetail, AuditEntry, UserRef

StatusFilter = Literal["active", "inactive"]


def _escape_like(value: str) -> str:
    """Escapa los comodines de LIKE para que la búsqueda sea literal."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filtered_users(
    q: str | None, role: str | None, status_filter: StatusFilter | None
) -> Select[User]:
    query = select(User)
    if q and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        query = query.where(
            or_(User.full_name.ilike(pattern, escape="\\"), User.email.ilike(pattern, escape="\\"))
        )
    if role is not None:
        query = query.where(User.role == role)
    if status_filter is not None:
        query = query.where(User.is_active.is_(status_filter == "active"))
    return query


async def list_users(
    db: AsyncSession,
    *,
    q: str | None,
    role: str | None,
    status_filter: StatusFilter | None,
    page: int,
    page_size: int,
) -> tuple[list[User], int]:
    """Usuarios que coinciden con la búsqueda y los filtros, de los más nuevos a los más viejos."""
    query = _filtered_users(q, role, status_filter)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    result = await db.scalars(
        query.order_by(User.created_at.desc(), User.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(result), total or 0


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "user_not_found")
    return user


async def user_detail(db: AsyncSession, user: User) -> AdminUserDetail:
    deactivated_by = (
        await db.get(User, user.deactivated_by) if user.deactivated_by is not None else None
    )
    return AdminUserDetail.model_validate(
        {
            **{
                field: getattr(user, field)
                for field in AdminUserDetail.model_fields
                if field not in ("deactivated_by", "studies_count")
            },
            "deactivated_by": UserRef.model_validate(deactivated_by) if deactivated_by else None,
        }
    )


async def list_audit(
    db: AsyncSession, user: User, *, page: int, page_size: int
) -> tuple[list[AuditEntry], int]:
    """Historial de acciones de los admins sobre la cuenta, de la más nueva a la más vieja."""
    admin = aliased(User)
    total = await db.scalar(
        select(func.count())
        .select_from(AdminAuditLog)
        .where(AdminAuditLog.target_user_id == user.id)
    )
    rows = await db.execute(
        select(AdminAuditLog, admin.id, admin.full_name)
        .outerjoin(admin, admin.id == AdminAuditLog.admin_id)
        .where(AdminAuditLog.target_user_id == user.id)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    entries = [
        AuditEntry.model_validate(
            {
                "id": entry.id,
                "created_at": entry.created_at,
                "action": entry.action,
                "admin": {"id": admin_id, "full_name": admin_name} if admin_id else None,
                "changes": entry.changes,
            }
        )
        for entry, admin_id, admin_name in rows
    ]
    return entries, total or 0
