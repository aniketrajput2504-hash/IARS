import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.audit.schemas import AuditLogItem, AuditLogListResponse
from app.modules.audit.service import AuditService
from app.modules.auth.dependencies import require_roles
from app.modules.users.models import User

router = APIRouter(prefix="/audit-logs", tags=["Audit"])


@router.get("", response_model=AuditLogListResponse)
async def list_audit_logs(
    actor_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    resource_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    created_from: datetime | None = Query(default=None, alias="from"),
    created_to: datetime | None = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> AuditLogListResponse:
    """Query immutable security and domain audit logs (Admin only)."""
    items, total = await AuditService(session).list_logs(
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        status=status,
        created_from=created_from,
        created_to=created_to,
        page=page,
        page_size=page_size,
    )
    return AuditLogListResponse(
        items=[AuditLogItem.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )
