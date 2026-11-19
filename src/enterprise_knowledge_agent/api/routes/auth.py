"""登录、当前用户与密码接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.api.schemas import ApiResponse
from enterprise_knowledge_agent.auth import service as auth_service
from enterprise_knowledge_agent.auth.dependencies import (
    CurrentUser,
    CurrentUserModel,
    login_rate_limiter,
)
from enterprise_knowledge_agent.auth.exceptions import (
    InvalidCredentialsError,
    LoginRateLimitedError,
)
from enterprise_knowledge_agent.auth.schemas import (
    ChangePasswordRequest,
    ChangePasswordResponse,
    LoginRequest,
    TokenResponse,
    UserRead,
)
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.session import get_db

router = APIRouter(prefix="/auth", tags=["认证"])
DbSession = Annotated[Session, Depends(get_db)]


def _rate_key(request: Request, username: str) -> str:
    client = request.client.host if request.client else "unknown"
    return f"{client}:{username.lower()}"


@router.post(
    "/login",
    response_model=ApiResponse[TokenResponse],
    summary="登录",
    description=(
        "校验本地账号并签发短期 JWT。用户名不存在与密码错误返回相同错误，"
        "并使用 dummy Argon2 校验降低用户名枚举时间侧信道。"
    ),
    responses={
        401: {"description": "用户名或密码错误"},
        429: {"description": "登录失败次数过多"},
        503: {"description": "JWT 未配置"},
    },
)
def login(payload: LoginRequest, request: Request, db: DbSession) -> ApiResponse[TokenResponse]:
    key = _rate_key(request, payload.username)
    retry_after = login_rate_limiter.retry_after(key)
    if retry_after is not None:
        raise LoginRateLimitedError(retry_after)
    try:
        result = auth_service.authenticate(db, username=payload.username, password=payload.password)
    except InvalidCredentialsError:
        locked_for = login_rate_limiter.record_failure(key)
        if locked_for is not None:
            raise LoginRateLimitedError(locked_for) from None
        raise
    login_rate_limiter.reset(key)
    settings = get_settings()
    return ApiResponse(
        data=TokenResponse(
            access_token=result.access_token,
            expires_in=settings.jwt_access_token_expire_minutes * 60,
            user=UserRead.model_validate(result.user),
        )
    )


@router.get(
    "/me",
    response_model=ApiResponse[UserRead],
    summary="当前用户",
)
def me(user: CurrentUser, db: DbSession) -> ApiResponse[UserRead]:
    model = auth_service.get_user(db, user.user_id)
    return ApiResponse(data=UserRead.model_validate(model))


@router.post(
    "/change-password",
    response_model=ApiResponse[ChangePasswordResponse],
    summary="修改当前用户密码",
    description="修改成功后 token_version 增加，旧 Token 立即失效，并返回新 Token。",
)
def change_password(
    payload: ChangePasswordRequest,
    user: CurrentUserModel,
    db: DbSession,
) -> ApiResponse[ChangePasswordResponse]:
    token, _expires_at = auth_service.change_password(
        db,
        user=user,
        current_password=payload.current_password,
        new_password=payload.new_password,
    )
    settings = get_settings()
    return ApiResponse(
        data=ChangePasswordResponse(
            message="密码已修改，旧登录凭证已失效",
            access_token=token,
            expires_in=settings.jwt_access_token_expire_minutes * 60,
        )
    )


@router.post(
    "/logout",
    response_model=ApiResponse[dict[str, str]],
    summary="退出登录",
    description="增加服务端 token_version，使当前用户所有旧 JWT 立即失效。",
)
def logout(user: CurrentUserModel, db: DbSession) -> ApiResponse[dict[str, str]]:
    auth_service.logout(db, user)
    return ApiResponse(data={"message": "已退出登录"})
