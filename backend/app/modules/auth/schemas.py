import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)

from app.core.security import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    normalize_email,
    validate_canonical_email,
)


def _normalize_email_input(value: object) -> object:
    if isinstance(value, str):
        normalized = normalize_email(value)
        if not normalized.isascii():
            raise ValueError("Email address must contain ASCII characters only")
        return normalized
    return value


def _validate_canonical_email(value: str) -> str:
    return validate_canonical_email(value)


NormalizedEmail = Annotated[
    EmailStr,
    BeforeValidator(_normalize_email_input),
    AfterValidator(_validate_canonical_email),
]


class RegisterRequest(BaseModel):
    """Payload for self-registration of a new listener account."""

    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
    display_name: str = Field(min_length=1, max_length=100)

    @field_validator("password")
    @classmethod
    def validate_password_not_all_whitespace(cls, value: str) -> str:
        """Reject all-whitespace passwords while preserving exact password characters."""
        if not value.strip():
            raise ValueError("Password must not consist solely of whitespace")
        return value

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_display_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class LoginRequest(BaseModel):
    """Payload for email/password authentication."""

    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class AuthUserResponse(BaseModel):
    """Publicly safe authenticated user summary returned by /auth endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    role: Literal["listener", "admin"]
    created_at: datetime


class CsrfTokenResponse(BaseModel):
    """Signed context-bound CSRF token returned by GET /api/v1/auth/csrf."""

    csrf_token: str
