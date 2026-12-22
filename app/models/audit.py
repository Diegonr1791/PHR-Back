import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

AUDIT_ACTIONS: Final = (
    "user.update",
    "user.deactivate",
    "user.reactivate",
    "user.temp_password",
)


class AdminAuditLog(Base):
    """Lo que hizo un admin sobre un usuario. `changes` es `{"campo": {"old": ..., "new": ...}}`.

    Nunca guarda contraseñas ni hashes: de una contraseña temporal solo queda la acción.
    """

    __tablename__ = "admin_audit_log"
    __table_args__ = (
        CheckConstraint(
            "action IN (" + ", ".join(f"'{a}'" for a in AUDIT_ACTIONS) + ")",
            name="action_valid",
        ),
        # Pantalla de detalle de usuario: historial de un usuario, del más nuevo al más viejo.
        Index("ix_admin_audit_log_target_created", "target_user_id", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    target_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE")
    )
    action: Mapped[str] = mapped_column(String(50))
    changes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
