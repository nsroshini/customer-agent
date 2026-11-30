import re
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.models.types import RoleName

# Deliberately simple: catches typos/garbage. Real ownership would need email verification.
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")


def _normalise_email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL_RE.fullmatch(value):
        raise ValueError("Invalid email address")
    return value


def _check_password(value: str) -> str:
    # Length-based policy (NIST SP 800-63B); max length bounds hashing cost.
    if value.strip() == "":
        raise ValueError("Password must not be blank")
    return value


Email = Annotated[str, Field(max_length=254), AfterValidator(_normalise_email)]
NewPassword = Annotated[str, Field(min_length=12, max_length=128), AfterValidator(_check_password)]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a client cannot sneak in e.g. "role": "admin"

    email: Email
    password: NewPassword
    full_name: str = Field(min_length=1, max_length=100)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105  (OAuth2 token type, not a secret)
    expires_at: datetime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role_name: RoleName
    created_at: datetime
