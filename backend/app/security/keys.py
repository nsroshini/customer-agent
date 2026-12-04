"""Purpose-specific HMAC keys derived from one secret.

The base secret is AUDIT_HMAC_KEY if set, otherwise JWT_SECRET_KEY. Each use gets its own
derived key (HMAC(base, label)), so the same secret is never used directly for two purposes.

Rotation note: changing the base secret means older audit-chain hashes can no longer be
verified with the new key, and devices that signed in before no longer count as "known" for
lockout purposes. Set AUDIT_HMAC_KEY explicitly so that JWT rotation does not affect them.
"""

import hashlib
import hmac
from functools import lru_cache

from app.core.config import get_settings


@lru_cache
def derive_key(label: str) -> bytes:
    s = get_settings()
    base = (s.audit_hmac_key or s.jwt_secret_key).get_secret_value().encode()
    return hmac.new(base, label.encode(), hashlib.sha256).digest()


def keyed_hash(label: str, value: str) -> str:
    return hmac.new(derive_key(label), value.encode(), hashlib.sha256).hexdigest()
