"""Registration, login (with account lockout) and logout."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import RevokedToken, Role, User
from app.models.types import RoleName
from app.security import audit
from app.security.masking import mask_email
from app.security.passwords import hash_password, verify_password
from app.security.tokens import TokenClaims, create_access_token


class EmailAlreadyRegisteredError(Exception):
    pass


class AuthenticationError(Exception):
    """Deliberately carries no detail: callers show one generic message."""


def get_role(db: Session, name: RoleName) -> Role:
    role = db.scalar(select(Role).where(Role.name == name))
    if role is None:
        raise RuntimeError(f"Role '{name}' missing — run migrations and the seed script.")
    return role


def register_customer(db: Session, email: str, password: str, full_name: str) -> User:
    """Public registration always creates a *customer*. Staff accounts are created by admins."""
    user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        role=get_role(db, RoleName.CUSTOMER),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        audit.record(db, "auth.register", "failure", details={"reason": "duplicate_email"})
        raise EmailAlreadyRegisteredError from None
    audit.record(db, "auth.register", "success", actor_user_id=user.id, commit=False)
    db.commit()
    return user


def authenticate(db: Session, email: str, password: str) -> tuple[str, datetime]:
    settings = get_settings()
    now = datetime.now(UTC)
    user = db.scalar(select(User).where(User.email == email))

    if user is not None and user.locked_until is not None and user.locked_until > now:
        verify_password(password, None)  # keep timing similar to a normal attempt
        audit.record(
            db, "auth.login", "denied", actor_user_id=user.id, details={"reason": "locked"}
        )
        raise AuthenticationError

    if not verify_password(password, user.password_hash if user else None):
        if user is not None:
            user.failed_login_count += 1
            if user.failed_login_count >= settings.max_failed_logins:
                user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
                user.failed_login_count = 0
        audit.record(
            db,
            "auth.login",
            "failure",
            actor_user_id=user.id if user else None,
            details={"email": mask_email(email), "locked": bool(user and user.locked_until)},
        )
        raise AuthenticationError

    if not user.is_active:
        audit.record(
            db, "auth.login", "denied", actor_user_id=user.id, details={"reason": "inactive"}
        )
        raise AuthenticationError

    user.failed_login_count = 0
    user.locked_until = None
    audit.record(db, "auth.login", "success", actor_user_id=user.id)
    return create_access_token(user.id, user.role_name.value)


def logout(db: Session, user: User, claims: TokenClaims) -> None:
    db.add(RevokedToken(jti=claims.jti, expires_at=claims.expires_at))
    # Housekeeping: revoked tokens are useless once they would have expired anyway.
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at < datetime.now(UTC)))
    audit.record(db, "auth.logout", "success", actor_user_id=user.id)
