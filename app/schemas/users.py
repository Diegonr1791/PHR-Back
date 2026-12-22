import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints, field_validator

from app.models import User
from app.schemas.auth import FullName, Password, TermsVersion


class UserMe(BaseModel):
    """La cuenta del usuario logueado. Nunca incluye el hash ni el `google_sub`."""

    id: uuid.UUID
    email: str
    full_name: str
    avatar_url: str | None
    role: Literal["user", "admin"]
    auth_provider: Literal["local", "google", "both"]
    has_password: bool
    must_change_password: bool
    consent_required: bool

    @classmethod
    def from_user(cls, user: User, current_terms_version: str) -> "UserMe":
        return cls.model_validate(
            {
                "id": user.id,
                "email": user.email,
                "full_name": user.full_name,
                "avatar_url": user.avatar_url,
                "role": user.role,
                "auth_provider": user.auth_provider,
                "has_password": user.has_password,
                "must_change_password": user.must_change_password,
                "consent_required": user.needs_consent(current_terms_version),
            }
        )


class PasswordChangeRequest(BaseModel):
    current_password: Password
    new_password: Password


class ConsentRequest(BaseModel):
    terms_version: TermsVersion


# Solo URLs https: el avatar se muestra en la web, que corre con HTTPS.
AvatarUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=512, pattern=r"^https://\S+$")
]


class ProfileUpdateRequest(BaseModel):
    """Campos opcionales: solo se cambia lo que viene. `avatar_url: null` quita el avatar."""

    full_name: FullName | None = None
    avatar_url: AvatarUrl | None = None

    @field_validator("full_name")
    @classmethod
    def full_name_not_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("full_name cannot be null")
        return value
