from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

# Validación básica de formato; la existencia real del email no se verifica en el MVP.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

Email = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=255, pattern=EMAIL_PATTERN)
]
FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
# El largo máximo real (72 bytes) lo controla la política de contraseñas, con `weak_password`.
Password = Annotated[str, Field(min_length=1, max_length=256)]
TermsVersion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class AuthConfig(BaseModel):
    registration_enabled: bool
    google_client_id: str | None
    terms_version: str


class RegisterRequest(BaseModel):
    full_name: FullName
    email: Email
    password: Password
    accept_terms: bool
    terms_version: TermsVersion


class LoginRequest(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    password: Password


class GoogleLoginRequest(BaseModel):
    id_token: Annotated[str, Field(min_length=1, max_length=4096)]
    # Solo hacen falta la primera vez, para crear la cuenta (si no, 428 consent_required).
    accept_terms: bool = False
    terms_version: TermsVersion | None = None
