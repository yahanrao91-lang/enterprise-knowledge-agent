"""JWT 签发与校验。

Token 只携带 user id、username、DB token_version 等必要信息；
角色和账号状态永远在每次请求时从数据库重新读取。
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from enterprise_knowledge_agent.auth.exceptions import (
    AuthNotConfiguredError,
    InvalidTokenError,
)
from enterprise_knowledge_agent.core.config import Settings, get_settings
from enterprise_knowledge_agent.models.user import User


@dataclass(frozen=True)
class DecodedToken:
    user_id: int
    username: str
    token_version: int
    expires_at: datetime


def _secret(settings: Settings) -> str:
    if not settings.jwt_configured or settings.jwt_secret_key is None:
        raise AuthNotConfiguredError(
            "JWT_SECRET_KEY 未配置或短于 32 字符，认证功能不可用",
        )
    return settings.jwt_secret_key.get_secret_value()


def create_access_token(
    user: User,
    *,
    settings: Settings | None = None,
    expires_minutes: int | None = None,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    cfg = settings or get_settings()
    secret = _secret(cfg)
    issued_at = now or datetime.now(UTC)
    minutes = expires_minutes or cfg.jwt_access_token_expire_minutes
    expires_at = issued_at + timedelta(minutes=minutes)
    payload: dict[str, Any] = {
        "sub": str(user.id),
        "username": user.username,
        "ver": user.token_version,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=cfg.jwt_algorithm)
    return token, expires_at


def decode_access_token(token: str, *, settings: Settings | None = None) -> DecodedToken:
    cfg = settings or get_settings()
    secret = _secret(cfg)
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[cfg.jwt_algorithm],
            options={"require": ["sub", "exp", "iat", "ver"]},
        )
        user_id = int(payload["sub"])
        username = str(payload["username"])
        token_version = int(payload["ver"])
        expires_at = datetime.fromtimestamp(int(payload["exp"]), tz=UTC)
    except (jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise InvalidTokenError("登录凭证无效或已过期") from exc
    return DecodedToken(
        user_id=user_id,
        username=username,
        token_version=token_version,
        expires_at=expires_at,
    )
