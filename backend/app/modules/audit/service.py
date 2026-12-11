import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import request_id_ctx
from app.modules.audit.models import AuditLog
from app.modules.audit.repository import AuditRepository

_REDACTED_KEYS = {
    "password",
    "password_hash",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "secret",
    "authorization",
    "transcript",
    "resume_text",
}


def sanitize_audit_details(details: dict[str, Any] | None) -> dict[str, Any]:
    """Strip any accidental secret or private content keys from audit details."""
    if not details:
        return {}
    sanitized: dict[str, Any] = {}
    for key, value in details.items():
        if any(bad in key.lower() for bad in _REDACTED_KEYS):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_audit_details(value)
        else:
            sanitized[key] = value
    return sanitized


class AuditService:
    """Service for writing and querying security audit logs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = AuditRepository(session)

    def stage_event(
        self,
        *,
        action: str,
        resource_type: str,
        status: str = "success",
        actor_id: uuid.UUID | None = None,
        actor_role: str | None = None,
        resource_id: uuid.UUID | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Add an audit event to the current transaction."""
        return self._repo.add(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            status=status,
            ip_address=ip_address,
            request_id=request_id or request_id_ctx.get(),
            details=sanitize_audit_details(details),
        )

    async def record_and_commit(
        self,
        *,
        action: str,
        resource_type: str,
        status: str = "success",
        actor_id: uuid.UUID | None = None,
        actor_role: str | None = None,
        resource_id: uuid.UUID | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Persist and immediately commit an audit event (used for 401/403/409 flows)."""
        entry = self.stage_event(
            action=action,
            resource_type=resource_type,
            status=status,
            actor_id=actor_id,
            actor_role=actor_role,
            resource_id=resource_id,
            ip_address=ip_address,
            request_id=request_id,
            details=details,
        )
        await self._session.commit()
        return entry

    async def list_logs(
        self,
        *,
        actor_id: uuid.UUID | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        status: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[AuditLog], int]:
        return await self._repo.list_logs(
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            status=status,
            created_from=created_from,
            created_to=created_to,
            page=page,
            page_size=page_size,
        )
