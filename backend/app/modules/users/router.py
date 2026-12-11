import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import require_roles
from app.modules.users.models import User
from app.modules.users.schemas import UserAdminUpdateRequest, UserListResponse, UserPublic
from app.modules.users.service import UserService

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("", response_model=UserListResponse)
async def list_users(
    role: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> UserListResponse:
    """List platform users (Admin only)."""
    items, total = await UserService(session).list_users(
        role=role,
        is_active=is_active,
        search=search,
        page=page,
        page_size=page_size,
    )
    return UserListResponse(
        items=[UserPublic.model_validate(u) for u in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.patch("/{user_id}", response_model=UserPublic)
async def update_user(
    user_id: uuid.UUID,
    payload: UserAdminUpdateRequest,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> UserPublic:
    """Update a user's RBAC role or active status (Admin only)."""
    ip_address = request.client.host if request.client else None
    updated = await UserService(session).update_user(
        target_user_id=user_id,
        payload=payload,
        actor=admin_user,
        ip_address=ip_address,
    )
    return UserPublic.model_validate(updated)
