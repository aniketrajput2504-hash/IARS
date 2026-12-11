from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.modules.auth.dependencies import AuthContext, get_auth_context, get_current_active_user
from app.modules.auth.schemas import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RefreshResponse,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
)
from app.modules.auth.service import AuthService
from app.modules.users.models import User
from app.modules.users.schemas import UserPublic

router = APIRouter(prefix="/auth", tags=["Auth"])
REFRESH_COOKIE_NAME = "refresh_token"


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    cfg = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=cfg.refresh_token_expire_days * 86400,
        httponly=True,
        secure=cfg.cookie_secure or cfg.environment == "production",
        samesite="lax",
        path=f"{cfg.api_v1_prefix}/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    cfg = get_settings()
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=f"{cfg.api_v1_prefix}/auth",
    )


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    payload: RegisterRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> RegisterResponse:
    """Self-register a new candidate account (privileged roles forbidden)."""
    ip_address = request.client.host if request.client else None
    user = await AuthService(session).register(payload, ip_address=ip_address)
    return RegisterResponse.model_validate(user)


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> TokenResponse:
    """Authenticate user credentials and issue HS256 access JWT + rotated refresh cookie."""
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("User-Agent")
    user, access_token, expires_in, raw_refresh = await AuthService(session).login(
        payload, ip_address=ip_address, user_agent=user_agent
    )
    _set_refresh_cookie(response, raw_refresh)
    return TokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.post("/refresh", response_model=RefreshResponse)
async def refresh(
    request: Request,
    response: Response,
    payload: RefreshRequest | None = None,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    session: AsyncSession = Depends(get_db_session),
) -> RefreshResponse:
    """Rotate refresh token and issue a fresh HS256 access token."""
    raw_token = refresh_cookie or (payload.refresh_token if payload else None)
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("User-Agent")

    access_token, expires_in, new_refresh = await AuthService(session).refresh(
        raw_token, ip_address=ip_address, user_agent=user_agent
    )
    _set_refresh_cookie(response, new_refresh)
    return RefreshResponse(access_token=access_token, expires_in=expires_in)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    payload: LogoutRequest | None = None,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    ctx: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Revoke current access JTI and refresh token family."""
    raw_token = refresh_cookie or (payload.refresh_token if payload else None)
    ip_address = request.client.host if request.client else None
    await AuthService(session).logout(
        user=ctx.user,
        access_jti=ctx.jti,
        access_exp=ctx.exp,
        raw_refresh_token=raw_token,
        ip_address=ip_address,
    )
    _clear_refresh_cookie(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserPublic)
async def me(
    current_user: User = Depends(get_current_active_user),
) -> UserPublic:
    """Return the currently authenticated user's profile."""
    return UserPublic.model_validate(current_user)
