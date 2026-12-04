"""Registration, login (with account lockout) and logout."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import LoginSource, RevokedToken, Role, User
from app.models.types import RoleName
from app.security import audit
from app.security.keys import keyed_hash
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


# --- Lockout (Phase 9 redesign: lockout-DoS mitigation without weakening authentication) ---
#
# Before: 5 failures from anywhere locked the account for everyone, so anyone who knew an
# email address could keep its owner locked out indefinitely.
# Now two layers, both persisted in the database (they survive restarts):
#   1. Per source: `max_failed_logins` failures from one client IP lock THAT source out of the
#      account for `lockout_minutes`. An attacker locks only themselves; the owner, from
#      another address, is unaffected. Password guessing per source stays as slow as before.
#   2. Per account: `account_protect_threshold` failures across all sources (a distributed
#      guessing attack) put the account in "protected mode" for `lockout_minutes`: only
#      sources that have signed in successfully before (within KNOWN_SOURCE_DAYS) may attempt
#      a login. Guessing from new addresses stops; the owner's usual device still works.
# Every refusal returns the same generic error as a wrong password, and costs the same time.
# Sources are stored as a keyed hash of the IP, never the IP itself.

KNOWN_SOURCE_DAYS = 90
_SOURCE_LABEL = "login-source-v1"


def source_key(client_ip: str) -> str:
    return keyed_hash(_SOURCE_LABEL, client_ip)


def _source(db: Session, user: User, key: str) -> LoginSource:
    row = db.scalar(
        select(LoginSource).where(LoginSource.user_id == user.id, LoginSource.source == key)
    )
    if row is None:  # transient until a failure or success is recorded (denials add no rows)
        row = LoginSource(user_id=user.id, source=key, failures=0)
    return row


def _deny(db: Session, user: User | None, password: str, reason: str, email: str) -> None:
    verify_password(password, None)  # same cost as a real attempt: no timing signal
    audit.record(
        db,
        "auth.login",
        "denied",
        actor_user_id=user.id if user else None,
        details={"reason": reason, "email": mask_email(email)},
    )
    raise AuthenticationError


def authenticate(
    db: Session, email: str, password: str, client_ip: str = "unknown"
) -> tuple[str, datetime]:
    settings = get_settings()
    now = datetime.now(UTC)
    lockout = timedelta(minutes=settings.lockout_minutes)
    user = db.scalar(select(User).where(User.email == email))
    src = _source(db, user, source_key(client_ip)) if user is not None else None

    if src is not None and src.locked_until is not None and src.locked_until > now:
        _deny(db, user, password, "source_locked", email)
    if user is not None and user.locked_until is not None and user.locked_until > now:
        known = (
            src is not None
            and src.last_success_at is not None
            and now - src.last_success_at < timedelta(days=KNOWN_SOURCE_DAYS)
        )
        if not known:
            _deny(db, user, password, "account_protected", email)

    if not verify_password(password, user.password_hash if user else None):
        if user is not None and src is not None:
            db.add(src)
            if src.window_start is None or now - src.window_start > lockout:
                src.window_start, src.failures = now, 0
            src.failures += 1
            if src.failures >= settings.max_failed_logins:
                src.locked_until, src.failures = now + lockout, 0
            user.failed_login_count += 1
            if user.failed_login_count >= settings.account_protect_threshold:
                user.locked_until, user.failed_login_count = now + lockout, 0
        audit.record(
            db,
            "auth.login",
            "failure",
            actor_user_id=user.id if user else None,
            details={
                "email": mask_email(email),
                "source_locked": bool(src and src.locked_until and src.locked_until > now),
                "account_protected": bool(user and user.locked_until and user.locked_until > now),
            },
        )
        raise AuthenticationError

    if not user.is_active:
        audit.record(
            db, "auth.login", "denied", actor_user_id=user.id, details={"reason": "inactive"}
        )
        raise AuthenticationError

    # Success: this source becomes "known". Protected mode is NOT lifted early: an ongoing
    # distributed attack should keep facing it until it expires.
    db.add(src)
    src.failures, src.window_start, src.locked_until, src.last_success_at = 0, None, None, now
    user.failed_login_count = 0
    audit.record(db, "auth.login", "success", actor_user_id=user.id)
    return create_access_token(user.id, user.role_name.value)


def logout(db: Session, user: User, claims: TokenClaims) -> None:
    db.add(RevokedToken(jti=claims.jti, expires_at=claims.expires_at))
    # Housekeeping: revoked tokens are useless once they would have expired anyway.
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at < datetime.now(UTC)))
    audit.record(db, "auth.logout", "success", actor_user_id=user.id)
