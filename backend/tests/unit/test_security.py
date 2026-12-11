import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    normalize_email,
    verify_password,
    verify_password_constant_time,
)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="development",
        jwt_secret_key="unit-test-secret-key-at-least-32-bytes-long",
    )


def test_argon2id_hash_and_verify() -> None:
    hashed = hash_password("StrongPass!12345")
    assert hashed.startswith("$argon2id$")
    assert verify_password("StrongPass!12345", hashed) is True
    assert verify_password("WrongPass!12345", hashed) is False
    assert verify_password_constant_time("anything", None) is False


def test_email_normalization() -> None:
    assert normalize_email("  Alice.Smith@Example.COM ") == "alice.smith@example.com"


def test_access_token_claims_and_validation() -> None:
    cfg = _settings()
    uid = uuid.uuid4()
    token, jti, expires_in = create_access_token(user_id=uid, role="candidate", settings=cfg)
    assert expires_in == 900

    payload = decode_access_token(token, settings=cfg)
    assert payload["sub"] == str(uid)
    assert payload["role"] == "candidate"
    assert payload["type"] == "access"
    assert payload["jti"] == jti
    assert payload["iss"] == cfg.jwt_issuer
    assert payload["aud"] == cfg.jwt_audience


def test_expired_tampered_wrong_issuer_audience_and_type_rejected() -> None:
    cfg = _settings()
    uid = uuid.uuid4()

    expired_token, _, _ = create_access_token(
        user_id=uid,
        role="candidate",
        settings=cfg,
        expires_delta=timedelta(seconds=-10),
    )
    with pytest.raises(UnauthorizedError) as exc_exp:
        decode_access_token(expired_token, settings=cfg)
    assert exc_exp.value.code == "TOKEN_EXPIRED"

    valid_token, _, _ = create_access_token(user_id=uid, role="candidate", settings=cfg)
    tampered = valid_token[:-4] + "XXXX"
    with pytest.raises(UnauthorizedError):
        decode_access_token(tampered, settings=cfg)

    now = datetime.now(UTC)
    wrong_iss = jwt.encode(
        {
            "sub": str(uid),
            "role": "candidate",
            "type": "access",
            "jti": str(uuid.uuid4()),
            "iss": "other-issuer",
            "aud": cfg.jwt_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        cfg.jwt_secret_key,
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(wrong_iss, settings=cfg)

    wrong_aud = jwt.encode(
        {
            "sub": str(uid),
            "role": "candidate",
            "type": "access",
            "jti": str(uuid.uuid4()),
            "iss": cfg.jwt_issuer,
            "aud": "wrong-audience",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        cfg.jwt_secret_key,
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(wrong_aud, settings=cfg)

    wrong_type = jwt.encode(
        {
            "sub": str(uid),
            "role": "candidate",
            "type": "refresh",
            "jti": str(uuid.uuid4()),
            "iss": cfg.jwt_issuer,
            "aud": cfg.jwt_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        cfg.jwt_secret_key,
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(wrong_type, settings=cfg)


def test_opaque_refresh_token_hashing() -> None:
    raw, digest = generate_refresh_token()
    assert len(digest) == 64
    assert hash_refresh_token(raw) == digest
    assert raw != digest
