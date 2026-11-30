"""Password hashing with Argon2id (pwdlib's recommended defaults)."""

from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()

# Verified against when an email does not exist, so a failed login takes about the same
# time whether or not the account exists (prevents user enumeration via timing).
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-equalisation")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    return _hasher.verify(password, password_hash)
