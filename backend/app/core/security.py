import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings, get_settings
from app.core.exceptions import UnauthorizedError

# OWASP-aligned Argon2id parameters from docs/06_AUTHENTICATION.md
_password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)

# Precomputed dummy hash to equalize login verification timing for unknown emails.
_DUMMY_ARGON2_HASH = _password_hasher.hash("dummy-timing-equalization-password")


def normalize_email(email: str) -> str:
    """Normalize email addresses consistently for uniqueness and lookup."""
    return email.strip().lower()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id PHC string."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_password_constant_time(
    plain_password: str, password_hash: str | None
) -> bool:
    """Verify password, running a dummy Argon2id check when hash is absent."""
    if not password_hash:
        verify_password(plain_password, _DUMMY_ARGON2_HASH)
        return False
    return verify_password(plain_password, password_hash)


def needs_rehash(password_hash: str) -> bool:
    """Check whether an existing Argon2id hash should be upgraded."""
    return _password_hasher.check_needs_rehash(password_hash)


def create_access_token(
    *,
    user_id: uuid.UUID,
    role: str,
    settings: Settings | None = None,
    expires_delta: timedelta | None = None,
) -> tuple[str, str, int]:
    """Create an HS256 JWT access token returning (token, jti, expires_in_seconds)."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    ttl = expires_delta or timedelta(minutes=cfg.access_token_expire_minutes)
    exp = now + ttl
    jti = str(uuid.uuid4())

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "jti": jti,
        "iss": cfg.jwt_issuer,
        "aud": cfg.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, cfg.jwt_secret_key, algorithm="HS256")
    return token, jti, max(int(ttl.total_seconds()), 1)


def decode_access_token(
    token: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Validate HS256 signature, expiration, issuer, audience, and token type."""
    cfg = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            cfg.jwt_secret_key,
            algorithms=["HS256"],
            issuer=cfg.jwt_issuer,
            audience=cfg.jwt_audience,
            options={"require": ["sub", "role", "type", "jti", "iss", "aud", "iat", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token has expired.", code="TOKEN_EXPIRED") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid access token.", code="TOKEN_INVALID") from exc

    if payload.get("type") != "access":
        raise UnauthorizedError("Invalid token type.", code="TOKEN_INVALID")

    return payload


def generate_refresh_token() -> tuple[str, str]:
    """Generate an opaque refresh token and its SHA-256 hex digest."""
    raw_token = secrets.token_urlsafe(48)
    return raw_token, hash_refresh_token(raw_token)


def hash_refresh_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque refresh token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
