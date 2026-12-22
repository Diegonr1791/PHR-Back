"""Respuestas de los endpoints de administración. Nunca incluyen datos clínicos (RN-U6)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class UserRef(BaseModel):
    """Otra cuenta mencionada en una respuesta, por ejemplo el admin que hizo una acción."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str


class AdminUserRow(BaseModel):
    """Una fila de la tabla de usuarios."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str
    auth_provider: Literal["local", "google", "both"]
    role: Literal["user", "admin"]
    is_active: bool
    created_at: datetime
    # Vale 0 hasta que llegue el módulo de carga de estudios.
    studies_count: int = 0


class AdminUserDetail(AdminUserRow):
    """El detalle de una cuenta, para la pantalla de detalle de usuario."""

    avatar_url: str | None
    has_password: bool
    must_change_password: bool
    consent_accepted_at: datetime | None
    terms_version: str | None
    deactivated_at: datetime | None
    deactivated_by: UserRef | None


class AdminUserPage(BaseModel):
    items: list[AdminUserRow]
    total: int
    page: int
    page_size: int


class AuditEntry(BaseModel):
    """Una acción de un admin sobre la cuenta. `admin` es null si esa cuenta ya no existe."""

    id: uuid.UUID
    created_at: datetime
    action: Literal["user.update", "user.deactivate", "user.reactivate", "user.temp_password"]
    admin: UserRef | None
    changes: dict[str, Any] | None


class AuditPage(BaseModel):
    items: list[AuditEntry]
    total: int
    page: int
    page_size: int
