"""Consultas y acciones del panel de administración. Toda acción sobre otro usuario se audita."""

import secrets
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError
from app.core.passwords import hash_password
from app.models import AdminAuditLog, User
from app.schemas.admin import AdminUserDetail, AuditEntry, UserRef
from app.services.users import get_user_by_email, normalize_email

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


# --- Acciones ---------------------------------------------------------------------

# Sin caracteres que se confunden al dictarlos o copiarlos a mano (0/O, 1/l/I).
_TEMP_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TEMP_LENGTH = 14


def generate_temporary_password() -> str:
    """Contraseña aleatoria que cumple la política (letra y número, 14 caracteres)."""
    while True:
        password = "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(_TEMP_LENGTH))
        if any(c.isalpha() for c in password) and any(c.isdigit() for c in password):
            return password


def _audit(
    db: AsyncSession,
    admin: User,
    target: User,
    action: str,
    changes: dict[str, Any] | None = None,
) -> None:
    db.add(
        AdminAuditLog(admin_id=admin.id, target_user_id=target.id, action=action, changes=changes)
    )


async def _is_last_active_admin(db: AsyncSession, user: User) -> bool:
    """Es el único admin activo: quitarle el rol o desactivarlo dejaría la app sin admin."""
    if user.role != "admin" or not user.is_active:
        return False
    others = await db.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == "admin", User.is_active.is_(True), User.id != user.id)
    )
    return not others


async def update_user(db: AsyncSession, admin: User, target: User, changes: dict[str, str]) -> User:
    """Edita nombre, email y rol. Audita solo los campos que de verdad cambian."""
    if "email" in changes:
        changes["email"] = normalize_email(changes["email"])
    diff = {
        field: {"old": getattr(target, field), "new": value}
        for field, value in changes.items()
        if getattr(target, field) != value
    }
    if not diff:
        return target

    if "role" in diff:
        if target.id == admin.id:
            raise AppError(status.HTTP_400_BAD_REQUEST, "cannot_change_own_role")
        if diff["role"]["new"] != "admin" and await _is_last_active_admin(db, target):
            raise AppError(status.HTTP_409_CONFLICT, "last_admin")
    if "email" in diff and await get_user_by_email(db, diff["email"]["new"]) is not None:
        raise AppError(status.HTTP_409_CONFLICT, "email_taken")

    for field, values in diff.items():
        setattr(target, field, values["new"])
    _audit(db, admin, target, "user.update", diff)
    try:
        await db.commit()
    except IntegrityError as exc:
        # Otro cambio simultáneo tomó el mismo email: el índice único decide.
        await db.rollback()
        raise AppError(status.HTTP_409_CONFLICT, "email_taken") from exc
    await db.refresh(target)
    return target


async def deactivate_user(db: AsyncSession, admin: User, target: User) -> User:
    """Baja lógica: la cuenta no puede entrar y sus sesiones se cierran. Nada se borra."""
    if target.id == admin.id:
        raise AppError(status.HTTP_400_BAD_REQUEST, "cannot_deactivate_self")
    if not target.is_active:
        return target
    if await _is_last_active_admin(db, target):
        raise AppError(status.HTTP_409_CONFLICT, "last_admin")

    target.is_active = False
    target.deactivated_at = datetime.now(UTC)
    target.deactivated_by = admin.id
    target.token_version += 1
    _audit(db, admin, target, "user.deactivate")
    await db.commit()
    await db.refresh(target)
    return target


async def reactivate_user(db: AsyncSession, admin: User, target: User) -> User:
    if target.is_active:
        return target
    target.is_active = True
    target.deactivated_at = None
    target.deactivated_by = None
    _audit(db, admin, target, "user.reactivate")
    await db.commit()
    await db.refresh(target)
    return target


async def set_temporary_password(db: AsyncSession, admin: User, target: User) -> str:
    """Asigna una contraseña temporal, obliga a cambiarla y cierra las sesiones de la cuenta.

    La auditoría registra solo la acción: la contraseña no se guarda en ningún lado en claro.
    """
    if target.id == admin.id:
        raise AppError(status.HTTP_400_BAD_REQUEST, "cannot_reset_own_password")
    if target.hashed_password is None:
        raise AppError(status.HTTP_400_BAD_REQUEST, "google_only_account")

    password = generate_temporary_password()
    target.hashed_password = hash_password(password)
    target.must_change_password = True
    target.token_version += 1
    _audit(db, admin, target, "user.temp_password")
    await db.commit()
    return password
