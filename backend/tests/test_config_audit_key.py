"""Production must use its own AUDIT_HMAC_KEY: no JWT-secret fallback, and startup refuses a
missing or invalid key. Development and tests keep working without one. Error messages never
contain secret values."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import ConfigError, Settings, load_settings
from app.security import keys

JWT = "jwt-secret-for-config-tests-0123456789abcdef"
GOOD_KEY = "q8Vf2kLx9Rz4Tn7Wb1Mc6Hd3Js5Pg0Ya-AuDiT_kEy"
BACKEND = Path(__file__).resolve().parents[1]


def _load(environment: str, audit: str | None = None, jwt: str = JWT) -> Settings:
    kwargs = {"_env_file": None, "environment": environment, "jwt_secret_key": jwt}
    if audit is not None:
        kwargs["audit_hmac_key"] = audit
    return load_settings(**kwargs)


@pytest.fixture(autouse=True)
def _no_audit_env(monkeypatch) -> None:
    monkeypatch.delenv("AUDIT_HMAC_KEY", raising=False)


# ---------------- development / test: fallback allowed ----------------


@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize("audit", [None, "", "   "])
def test_non_production_works_without_key(environment, audit):
    s = _load(environment, audit)
    assert s.audit_hmac_key is None
    assert keys.base_secret(s) == JWT.encode()  # documented dev fallback


@pytest.mark.parametrize("environment", ["development", "test"])
def test_non_production_uses_key_when_set(environment):
    s = _load(environment, GOOD_KEY)
    assert keys.base_secret(s) == GOOD_KEY.encode()


def test_non_production_still_rejects_short_key():
    with pytest.raises(ConfigError, match="AUDIT_HMAC_KEY"):
        _load("development", "too-short-key")


# ---------------- production: separate valid key required ----------------


def test_production_with_valid_key_starts_and_uses_it():
    s = _load("production", GOOD_KEY)
    assert keys.base_secret(s) == GOOD_KEY.encode()
    assert keys.base_secret(s) != JWT.encode()


@pytest.mark.parametrize("audit", [None, "", "   "])
def test_production_without_key_is_refused(audit):
    with pytest.raises(ConfigError, match="AUDIT_HMAC_KEY is required") as exc:
        _load("production", audit)
    assert JWT not in str(exc.value)


@pytest.mark.parametrize(
    ("audit", "reason"),
    [
        ("short-audit-key-value", "at least 32"),  # too short
        (JWT, "separate secret"),  # copy of the JWT secret
        ("a" * 48, "placeholder"),  # no randomness
        ("changemechangemechangemechangeme", "placeholder"),
    ],
)
def test_production_invalid_key_is_refused_without_echoing_it(audit, reason):
    with pytest.raises(ConfigError, match=reason) as exc:
        _load("production", audit)
    message = str(exc.value)
    assert audit not in message and JWT not in message
    # No pydantic error (which carries the raw input) in the printed traceback.
    assert exc.value.__cause__ is None
    assert exc.value.__context__ is None or exc.value.__suppress_context__


def test_no_fallback_even_if_settings_bypass_validation():
    # model_copy skips validators; key derivation must still refuse the JWT fallback.
    s = _load("development").model_copy(update={"environment": "production"})
    with pytest.raises(ConfigError, match="no JWT secret fallback"):
        keys.base_secret(s)


def test_invalid_jwt_secret_is_not_echoed():
    with pytest.raises(ConfigError, match="JWT_SECRET_KEY") as exc:
        _load("development", jwt="short-jwt-secret")
    assert "short-jwt-secret" not in str(exc.value)


# ---------------- real process startup ----------------


def _start(env_overrides: dict[str, str], tmp_path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "AUDIT_HMAC_KEY"}
    env.update(
        DATABASE_URL=f"sqlite:///{(tmp_path / 'startup.db').as_posix()}",
        JWT_SECRET_KEY=JWT,
        AUDIT_HMAC_KEY="",  # overrides any value in the developer's .env
        SYNC_WORKER_ENABLED="false",
    )
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-c", "import app.main; print('STARTED')"],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize(
    ("overrides", "starts"),
    [
        ({"ENVIRONMENT": "development"}, True),
        ({"ENVIRONMENT": "production", "AUDIT_HMAC_KEY": GOOD_KEY}, True),
        ({"ENVIRONMENT": "production"}, False),
        ({"ENVIRONMENT": "production", "AUDIT_HMAC_KEY": JWT}, False),
        ({"ENVIRONMENT": "production", "AUDIT_HMAC_KEY": "short-audit-key-value"}, False),
    ],
    ids=["dev-no-key", "prod-valid", "prod-missing", "prod-jwt-copy", "prod-short"],
)
def test_app_startup(overrides, starts, tmp_path):
    result = _start(overrides, tmp_path)
    output = result.stdout + result.stderr
    if starts:
        assert result.returncode == 0, result.stderr[-2000:]
        assert "STARTED" in result.stdout
    else:
        assert result.returncode != 0
        assert "STARTED" not in result.stdout
        assert "ConfigError" in output and "AUDIT_HMAC_KEY" in output
    assert JWT not in output
    if "AUDIT_HMAC_KEY" in overrides:
        assert overrides["AUDIT_HMAC_KEY"] not in output
