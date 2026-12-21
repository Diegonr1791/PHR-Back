import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ROLES: Final = ("user", "admin")
AUTH_PROVIDERS: Final = ("local", "google", "both")


def _in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="role_valid"),
        CheckConstraint(_in("auth_provider", AUTH_PROVIDERS), name="auth_provider_valid"),
        # Emails normalizados (strip + lower): el índice único no distingue mayúsculas.
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        # Una cuenta local necesita el hash de la contraseña; una de Google, el subject de Google.
        CheckConstraint(
            "auth_provider = 'google' OR hashed_password IS NOT NULL", name="local_has_password"
        ),
        CheckConstraint("auth_provider = 'local' OR google_sub IS NOT NULL", name="google_has_sub"),
        # Los datos de desactivación están cargados si y solo si la cuenta está inactiva.
        CheckConstraint(
            "is_active OR deactivated_at IS NOT NULL", name="inactive_has_deactivated_at"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    email: Mapped[str] = mapped_column(String(255), unique=True)
    hashed_password: Mapped[str | None] = mapped_column(String(255))
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    auth_provider: Mapped[str] = mapped_column(String(10), default="local")
    full_name: Mapped[str] = mapped_column(String(255))
    avatar_url: Mapped[str | None] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(10), default="user", server_default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    consent_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terms_version: Mapped[str | None] = mapped_column(String(20))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @property
    def has_password(self) -> bool:
        return self.hashed_password is not None

    def needs_consent(self, current_terms_version: str) -> bool:
        """Nunca aceptó los términos, o aceptó una versión anterior a la vigente."""
        return self.consent_accepted_at is None or self.terms_version != current_terms_version
