"""FastAPI dependencies for authentication and role-based access control."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import RevokedToken, User
from app.models.types import RoleName
from app.security import audit
from app.security.tokens import InvalidTokenError, TokenClaims, decode_access_token

_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)

DbSession = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class AuthContext:
    user: User
    claims: TokenClaims


def get_auth_context(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AuthContext:
    if credentials is None:
        raise _UNAUTHORIZED
    try:
        claims = decode_access_token(credentials.credentials)
    except InvalidTokenError:
        raise _UNAUTHORIZED from None

    if db.get(RevokedToken, claims.jti) is not None:
        raise _UNAUTHORIZED

    user = db.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise _UNAUTHORIZED
    return AuthContext(user=user, claims=claims)


def get_current_user(ctx: Annotated[AuthContext, Depends(get_auth_context)]) -> User:
    return ctx.user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed: RoleName) -> Callable[..., User]:
    """Dependency factory: `Depends(require_roles(RoleName.ADMIN))`."""

    def checker(user: CurrentUser, db: DbSession) -> User:
        if user.role_name not in allowed:
            audit.record(
                db,
                "authz.denied",
                "denied",
                actor_user_id=user.id,
                details={"required": [r.value for r in allowed], "role": user.role_name.value},
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return user

    return checker


STAFF_ROLES = (RoleName.SUPPORT_AGENT, RoleName.ADMIN)
