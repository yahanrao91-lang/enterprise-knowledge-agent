"""FastAPI 认证依赖。"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.auth.exceptions import (
    AccountDisabledError,
    AuthenticationRequiredError,
    ForbiddenError,
    InvalidTokenError,
)
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.auth.rate_limit import LoginRateLimiter
from enterprise_knowledge_agent.auth.tokens import decode_access_token
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.models.enums import UserRole
from enterprise_knowledge_agent.models.user import User

_bearer = HTTPBearer(auto_error=False, description="Bearer JWT")

_settings = get_settings()
login_rate_limiter = LoginRateLimiter(
    max_attempts=_settings.auth_login_max_attempts,
    window_seconds=_settings.auth_login_window_seconds,
    lock_seconds=_settings.auth_login_lock_seconds,
)


def get_current_user_model(
    db: Annotated[Session, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> User:
    """解码 JWT 后从数据库重新读取账号状态与角色。"""
    if credentials is None or not credentials.credentials:
        raise AuthenticationRequiredError("需要登录后才能访问")
    decoded = decode_access_token(credentials.credentials)
    user = db.get(User, decoded.user_id)
    if user is None:
        raise InvalidTokenError("登录凭证无效或已过期")
    if not user.is_active:
        raise AccountDisabledError("账号已被禁用")
    if user.token_version != decoded.token_version:
        raise InvalidTokenError("登录凭证已失效，请重新登录")
    return user


def get_current_user(
    user: Annotated[User, Depends(get_current_user_model)],
) -> Principal:
    return Principal(
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        department=user.department,
        role=UserRole(user.role),
        token_version=user.token_version,
    )


CurrentUser = Annotated[Principal, Depends(get_current_user)]
CurrentUserModel = Annotated[User, Depends(get_current_user_model)]


def require_roles(*roles: UserRole) -> Callable[..., Principal]:
    allowed = frozenset(roles)

    def dependency(user: CurrentUser) -> Principal:
        if user.role not in allowed:
            raise ForbiddenError("当前用户没有执行该操作的权限")
        return user

    return dependency


def require_admin() -> Callable[..., Principal]:
    return require_roles(UserRole.ADMIN)


def require_support_or_admin() -> Callable[..., Principal]:
    return require_roles(UserRole.IT_SUPPORT, UserRole.ADMIN)
