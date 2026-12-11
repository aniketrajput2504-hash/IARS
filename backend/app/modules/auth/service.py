import time
import uuid
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError
from app.core.logging import get_logger
from app.core.rate_limit import enforce_rate_limit
from app.core.redis import redis_manager
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    needs_rehash,
    normalize_email,
    verify_password_constant_time,
)
from app.modules.audit.service import AuditService
from app.modules.auth.models import RefreshToken
from app.modules.auth.repository import RefreshTokenRepository
from app.modules.auth.schemas import LoginRequest, RegisterRequest
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.shared.base_model import utcnow

logger = get_logger(__name__)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


class AuthService:
    """Handles registration, login, JWT issuance, refresh rotation, and logout."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        redis_client: Redis | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._user_repo = UserRepository(session)
        self._token_repo = RefreshTokenRepository(session)
        self._audit = AuditService(session)
        self._redis = redis_client or redis_manager.client
        self._settings = settings or get_settings()

    async def register(
        self,
        payload: RegisterRequest,
        *,
        ip_address: str | None = None,
    ) -> User:
        normalized_email = normalize_email(payload.email)
        await enforce_rate_limit(
            scope="register",
            identifier=f"{ip_address or 'unknown'}:{normalized_email}",
            redis_client=self._redis,
        )

        existing = await self._user_repo.get_by_email(normalized_email)
        if existing is not None:
            await self._audit.record_and_commit(
                action="auth.register.conflict",
                resource_type="user",
                resource_id=existing.id,
                status="failure",
                ip_address=ip_address,
                details={"email_domain": normalized_email.split("@")[-1]},
            )
            raise ConflictError(
                "An account with this email already exists.",
                code="EMAIL_ALREADY_EXISTS",
            )

        user = User(
            email=normalized_email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name.strip(),
            role="candidate",
            is_active=True,
        )
        self._user_repo.add(user)
        await self._session.flush()

        self._audit.stage_event(
            action="auth.register.success",
            resource_type="user",
            resource_id=user.id,
            status="success",
            actor_id=user.id,
            actor_role=user.role,
            ip_address=ip_address,
            details={"role": user.role},
        )
        await self._session.commit()
        await self._session.refresh(user)
        return user

    async def login(
        self,
        payload: LoginRequest,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[User, str, int, str]:
        normalized_email = normalize_email(payload.email)
        await enforce_rate_limit(
            scope="login",
            identifier=f"{ip_address or 'unknown'}:{normalized_email}",
            redis_client=self._redis,
        )

        user = await self._user_repo.get_by_email(normalized_email)
        password_valid = verify_password_constant_time(
            payload.password, user.password_hash if user else None
        )

        if user is None or not password_valid:
            await self._audit.record_and_commit(
                action="auth.login.failed",
                resource_type="user",
                resource_id=user.id if user else None,
                status="failure",
                actor_id=user.id if user else None,
                actor_role=user.role if user else None,
                ip_address=ip_address,
                details={"reason": "invalid_credentials"},
            )
            raise UnauthorizedError(
                "Invalid email or password.",
                code="INVALID_CREDENTIALS",
            )

        if not user.is_active:
            await self._audit.record_and_commit(
                action="auth.login.disabled",
                resource_type="user",
                resource_id=user.id,
                status="denied",
                actor_id=user.id,
                actor_role=user.role,
                ip_address=ip_address,
                details={"reason": "account_inactive"},
            )
            raise ForbiddenError("Account is disabled.", code="ACCOUNT_INACTIVE")

        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(payload.password)

        user.last_login_at = utcnow()

        access_token, _jti, expires_in = create_access_token(
            user_id=user.id,
            role=user.role,
            settings=self._settings,
        )
        raw_refresh, refresh_hash = generate_refresh_token()
        refresh_row = RefreshToken(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=refresh_hash,
            expires_at=utcnow() + timedelta(days=self._settings.refresh_token_expire_days),
            ip_address=ip_address,
            user_agent=(user_agent or "")[:512] or None,
        )
        self._token_repo.add(refresh_row)

        self._audit.stage_event(
            action="auth.login.success",
            resource_type="user",
            resource_id=user.id,
            status="success",
            actor_id=user.id,
            actor_role=user.role,
            ip_address=ip_address,
            details={"family_id": str(refresh_row.family_id)},
        )
        await self._session.commit()
        return user, access_token, expires_in, raw_refresh

    async def refresh(
        self,
        raw_refresh_token: str | None,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[str, int, str]:
        if not raw_refresh_token:
            raise UnauthorizedError("Refresh token is missing.", code="TOKEN_MISSING")

        token_hash = hash_refresh_token(raw_refresh_token)
        existing = await self._token_repo.get_by_hash(token_hash)
        if existing is None:
            await self._audit.record_and_commit(
                action="auth.refresh.invalid",
                resource_type="refresh_token",
                status="failure",
                ip_address=ip_address,
                details={"reason": "unknown_token"},
            )
            raise UnauthorizedError("Invalid refresh token.", code="TOKEN_INVALID")

        if existing.revoked_at is not None:
            await self._token_repo.revoke_family(existing.family_id)
            await self._audit.record_and_commit(
                action="auth.refresh.reuse_detected",
                resource_type="refresh_token",
                resource_id=existing.id,
                status="denied",
                actor_id=existing.user_id,
                ip_address=ip_address,
                details={"family_id": str(existing.family_id)},
            )
            raise UnauthorizedError(
                "Refresh token reuse detected. Session family revoked.",
                code="TOKEN_INVALID",
            )

        now = utcnow()
        if _ensure_utc(existing.expires_at) <= now:
            existing.revoked_at = now
            await self._audit.record_and_commit(
                action="auth.refresh.expired",
                resource_type="refresh_token",
                resource_id=existing.id,
                status="failure",
                actor_id=existing.user_id,
                ip_address=ip_address,
            )
            raise UnauthorizedError("Refresh token has expired.", code="TOKEN_EXPIRED")

        user = await self._user_repo.get_by_id(existing.user_id)
        if user is None or not user.is_active:
            await self._token_repo.revoke_family(existing.family_id)
            await self._audit.record_and_commit(
                action="auth.refresh.disabled_account",
                resource_type="user",
                resource_id=existing.user_id,
                status="denied",
                actor_id=existing.user_id,
                ip_address=ip_address,
            )
            raise ForbiddenError("Account is disabled.", code="ACCOUNT_INACTIVE")

        new_raw_refresh, new_hash = generate_refresh_token()
        new_row = RefreshToken(
            user_id=user.id,
            family_id=existing.family_id,
            token_hash=new_hash,
            expires_at=now + timedelta(days=self._settings.refresh_token_expire_days),
            ip_address=ip_address,
            user_agent=(user_agent or "")[:512] or None,
        )
        self._token_repo.add(new_row)
        await self._session.flush()

        existing.revoked_at = now
        existing.replaced_by_id = new_row.id

        access_token, _jti, expires_in = create_access_token(
            user_id=user.id,
            role=user.role,
            settings=self._settings,
        )

        self._audit.stage_event(
            action="auth.refresh.success",
            resource_type="refresh_token",
            resource_id=new_row.id,
            status="success",
            actor_id=user.id,
            actor_role=user.role,
            ip_address=ip_address,
            details={"family_id": str(existing.family_id)},
        )
        await self._session.commit()
        return access_token, expires_in, new_raw_refresh

    async def logout(
        self,
        *,
        user: User,
        access_jti: str,
        access_exp: int,
        raw_refresh_token: str | None = None,
        ip_address: str | None = None,
    ) -> None:
        if self._redis is not None:
            remaining_ttl = max(int(access_exp - time.time()), 1)
            try:
                await self._redis.set(f"revoked_jti:{access_jti}", "1", ex=remaining_ttl)
            except Exception as exc:
                logger.warning("redis_jti_denylist_failed", error=str(exc))

        revoked_family: str | None = None
        if raw_refresh_token:
            token_row = await self._token_repo.get_by_hash(
                hash_refresh_token(raw_refresh_token)
            )
            if token_row is not None and token_row.user_id == user.id:
                await self._token_repo.revoke_family(token_row.family_id)
                revoked_family = str(token_row.family_id)

        self._audit.stage_event(
            action="auth.logout",
            resource_type="user",
            resource_id=user.id,
            status="success",
            actor_id=user.id,
            actor_role=user.role,
            ip_address=ip_address,
            details={"family_id": revoked_family},
        )
        await self._session.commit()
