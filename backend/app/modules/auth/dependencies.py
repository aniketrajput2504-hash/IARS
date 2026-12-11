import uuid
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.logging import get_logger
from app.core.redis import redis_manager
from app.core.security import decode_access_token
from app.modules.audit.service import AuditService
from app.modules.users.models import User
from app.modules.users.repository import UserRepository

logger = get_logger(__name__)
_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(slots=True)
class AuthContext:
    """Authenticated user plus decoded access JWT metadata."""

    user: User
    jti: str
    exp: int
    iat: int


async def get_auth_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
) -> AuthContext:
    """Validate Bearer JWT, check Redis revocation lists, and verify active account."""
    ip_address = request.client.host if request.client else None
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing Bearer access token.", code="TOKEN_MISSING")

    payload = decode_access_token(credentials.credentials)
    jti = str(payload["jti"])
    sub = str(payload["sub"])
    iat = int(payload["iat"])
    exp = int(payload["exp"])

    try:
        user_id = uuid.UUID(sub)
    except ValueError as exc:
        raise UnauthorizedError("Invalid token subject.", code="TOKEN_INVALID") from exc

    redis = redis_manager.client
    if redis is not None:
        try:
            if await redis.exists(f"revoked_jti:{jti}"):
                raise UnauthorizedError("Access token has been revoked.", code="TOKEN_REVOKED")
            revoked_before = await redis.get(f"user_revoked_before:{user_id}")
            if revoked_before is not None and iat <= int(revoked_before):
                raise UnauthorizedError("User session has been revoked.", code="TOKEN_REVOKED")
        except UnauthorizedError:
            raise
        except Exception as exc:
            logger.warning("redis_revocation_check_failed", error=str(exc))

    user = await UserRepository(session).get_by_id(user_id)
    if user is None:
        raise UnauthorizedError("User account not found.", code="TOKEN_INVALID")

    if not user.is_active:
        await AuditService(session).record_and_commit(
            action="auth.access.disabled_account",
            resource_type="user",
            resource_id=user.id,
            status="denied",
            actor_id=user.id,
            actor_role=user.role,
            ip_address=ip_address,
        )
        raise ForbiddenError("Account is disabled.", code="ACCOUNT_INACTIVE")

    return AuthContext(user=user, jti=jti, exp=exp, iat=iat)


async def get_current_active_user(
    ctx: AuthContext = Depends(get_auth_context),
) -> User:
    """Return the authenticated active User."""
    return ctx.user


def require_roles(*allowed_roles: str):
    """Dependency factory enforcing RBAC roles and auditing denials."""

    async def _role_guard(
        request: Request,
        current_user: User = Depends(get_current_active_user),
        session: AsyncSession = Depends(get_db_session),
    ) -> User:
        if current_user.role not in allowed_roles:
            ip_address = request.client.host if request.client else None
            await AuditService(session).record_and_commit(
                action="authz.role_denied",
                resource_type="endpoint",
                status="denied",
                actor_id=current_user.id,
                actor_role=current_user.role,
                ip_address=ip_address,
                details={
                    "path": request.url.path,
                    "method": request.method,
                    "required_roles": list(allowed_roles),
                },
            )
            raise ForbiddenError(
                "You do not have permission to perform this action.",
                code="INSUFFICIENT_ROLE",
            )
        return current_user

    return _role_guard
