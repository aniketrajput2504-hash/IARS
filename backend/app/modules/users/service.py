import time
import uuid

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.logging import get_logger
from app.core.redis import redis_manager
from app.modules.audit.service import AuditService
from app.modules.auth.repository import RefreshTokenRepository
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UserAdminUpdateRequest

logger = get_logger(__name__)


class UserService:
    """User management operations (admin scoped)."""

    def __init__(
        self,
        session: AsyncSession,
        redis_client: Redis | None = None,
    ) -> None:
        self._session = session
        self._repo = UserRepository(session)
        self._token_repo = RefreshTokenRepository(session)
        self._audit = AuditService(session)
        self._redis = redis_client or redis_manager.client

    async def list_users(
        self,
        *,
        role: str | None = None,
        is_active: bool | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[User], int]:
        return await self._repo.list_users(
            role=role,
            is_active=is_active,
            search=search,
            page=page,
            page_size=page_size,
        )

    async def update_user(
        self,
        *,
        target_user_id: uuid.UUID,
        payload: UserAdminUpdateRequest,
        actor: User,
        ip_address: str | None = None,
    ) -> User:
        target = await self._repo.get_by_id(target_user_id)
        if target is None:
            raise NotFoundError("User not found.", code="USER_NOT_FOUND")

        if target.id == actor.id and (
            (payload.role is not None and payload.role != actor.role)
            or payload.is_active is False
        ):
            raise BadRequestError(
                "Administrators cannot demote or deactivate their own account.",
                code="CANNOT_MODIFY_SELF",
            )

        changes: dict[str, dict[str, object]] = {}
        revoke_sessions = False

        if payload.role is not None and payload.role != target.role:
            changes["role"] = {"from": target.role, "to": payload.role}
            target.role = payload.role
            revoke_sessions = True

        if payload.is_active is not None and payload.is_active != target.is_active:
            changes["is_active"] = {"from": target.is_active, "to": payload.is_active}
            target.is_active = payload.is_active
            revoke_sessions = True

        if revoke_sessions:
            await self._token_repo.revoke_all_for_user(target.id)
            await self._mark_user_tokens_revoked(target.id)

        self._audit.stage_event(
            action="user.updated",
            resource_type="user",
            resource_id=target.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={"changes": changes},
        )
        await self._session.commit()
        await self._session.refresh(target)
        return target

    async def _mark_user_tokens_revoked(self, user_id: uuid.UUID) -> None:
        if self._redis is None:
            return
        ttl = get_settings().access_token_expire_minutes * 60 + 5
        try:
            await self._redis.set(
                f"user_revoked_before:{user_id}",
                str(int(time.time())),
                ex=ttl,
            )
        except Exception as exc:
            logger.warning("redis_user_revocation_failed", user_id=str(user_id), error=str(exc))
