"""Purpose-specific HMAC keys derived from one secret.

The base secret is AUDIT_HMAC_KEY. Outside production only, it falls back to JWT_SECRET_KEY
so local development works without extra setup. Each use gets its own
derived key (HMAC(base, label)), so the same secret is never used directly for two purposes.

Rotation note: changing the base secret means older audit-chain hashes can no longer be
verified with the new key, and devices that signed in before no longer count as "known" for
lockout purposes. Set AUDIT_HMAC_KEY explicitly so that JWT rotation does not affect them.
"""

import hashlib
import hmac
from functools import lru_cache

from app.core.config import ConfigError, Settings, get_settings


def base_secret(s: Settings) -> bytes:
    if s.audit_hmac_key is not None:
        return s.audit_hmac_key.get_secret_value().encode()
    if s.environment == "production":
        # Startup already refuses this (config._check_production); never fall back regardless.
        raise ConfigError("AUDIT_HMAC_KEY is required in production; no JWT secret fallback.")
    return s.jwt_secret_key.get_secret_value().encode()


@lru_cache
def derive_key(label: str) -> bytes:
    return hmac.new(base_secret(get_settings()), label.encode(), hashlib.sha256).digest()


def keyed_hash(label: str, value: str) -> str:
    return hmac.new(derive_key(label), value.encode(), hashlib.sha256).hexdigest()
