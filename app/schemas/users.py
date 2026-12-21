import uuid
from typing import Literal

from pydantic import BaseModel

from app.models import User
from app.schemas.auth import Password, TermsVersion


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
