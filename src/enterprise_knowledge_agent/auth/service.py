"""用户、登录与密码修改服务。"""

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.audit.service import record_event
from enterprise_knowledge_agent.auth.exceptions import (
    InvalidCredentialsError,
    LastAdminProtectedError,
    UsernameConflictError,
    UserNotFoundError,
)
from enterprise_knowledge_agent.auth.passwords import (
    hash_password,
    verify_dummy_password,
    verify_password,
)
from enterprise_knowledge_agent.auth.tokens import create_access_token
from enterprise_knowledge_agent.core.time import utcnow
from enterprise_knowledge_agent.db.session import transaction
from enterprise_knowledge_agent.models.enums import ActorType, AuditAction, UserRole
from enterprise_knowledge_agent.models.user import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoginResult:
    user: User
    access_token: str
    expires_at: datetime


def find_user_by_username(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.username) == username.lower()))


def get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise UserNotFoundError(f"用户 {user_id} 不存在")
    return user


def authenticate(db: Session, *, username: str, password: str) -> LoginResult:
    """校验用户名密码；失败统一返回 INVALID_CREDENTIALS。"""
    user = find_user_by_username(db, username)
    if user is None:
        # 用户不存在也执行一次真实 Argon2 校验，降低时间侧信道
        verify_dummy_password(password)
        _audit_login(db, username=username, user=None, success=False)
        raise InvalidCredentialsError("用户名或密码错误")

    if not verify_password(password, user.password_hash):
        _audit_login(db, username=username, user=user, success=False)
        raise InvalidCredentialsError("用户名或密码错误")

    if not user.is_active:
        _audit_login(db, username=username, user=user, success=False, reason="disabled")
        raise InvalidCredentialsError("用户名或密码错误")

    try:
        with transaction(db):
            user.last_login_at = utcnow()
            record_event(
                db,
                action=AuditAction.USER_LOGIN,
                actor_type=ActorType.USER,
                actor_name=user.display_name,
                actor_user_id=user.id,
                details={"username": user.username, "role": user.role.value},
            )
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("登录审计写入失败")
        raise InvalidCredentialsError("登录失败，请稍后重试") from exc

    token, expires_at = create_access_token(user)
    return LoginResult(user=user, access_token=token, expires_at=expires_at)


def _audit_login(
    db: Session,
    *,
    username: str,
    user: User | None,
    success: bool,
    reason: str | None = None,
) -> None:
    try:
        with transaction(db):
            record_event(
                db,
                action=AuditAction.USER_LOGIN if success else AuditAction.USER_LOGIN_FAILED,
                actor_type=ActorType.USER,
                actor_name=(user.display_name if user else username)[:100],
                actor_user_id=user.id if user else None,
                details={
                    "username": username,
                    "success": success,
                    **({"reason": reason} if reason else {}),
                },
            )
    except SQLAlchemyError:
        db.rollback()
        logger.warning("登录失败审计写入失败")


def logout(db: Session, user: User) -> None:
    """增加 token_version，使该用户此前签发的所有 Token 立即失效。"""
    try:
        with transaction(db):
            user.token_version += 1
            record_event(
                db,
                action=AuditAction.USER_LOGOUT,
                actor_type=ActorType.USER,
                actor_name=user.display_name,
                actor_user_id=user.id,
                details={"username": user.username},
            )
    except SQLAlchemyError:
        db.rollback()
        logger.exception("退出登录写入失败")
        raise


def change_password(
    db: Session,
    *,
    user: User,
    current_password: str,
    new_password: str,
) -> tuple[str, datetime]:
    if not verify_password(current_password, user.password_hash):
        record_event(
            db,
            action=AuditAction.USER_LOGIN_FAILED,
            actor_type=ActorType.USER,
            actor_name=user.display_name,
            actor_user_id=user.id,
            details={"username": user.username, "reason": "password_change_failed"},
        )
        db.commit()
        raise InvalidCredentialsError("当前密码错误")

    new_hash = hash_password(new_password)
    try:
        with transaction(db):
            user.password_hash = new_hash
            user.token_version += 1
            record_event(
                db,
                action=AuditAction.PASSWORD_CHANGED,
                actor_type=ActorType.USER,
                actor_name=user.display_name,
                actor_user_id=user.id,
                details={"username": user.username},
            )
    except SQLAlchemyError:
        db.rollback()
        logger.exception("修改密码失败")
        raise
    token, expires_at = create_access_token(user)
    return token, expires_at


def list_users(db: Session, *, limit: int = 100, offset: int = 0) -> tuple[list[User], int]:
    total = int(db.scalar(select(func.count()).select_from(User)) or 0)
    users = list(db.scalars(select(User).order_by(User.id).limit(limit).offset(offset)).all())
    return users, total


def create_user(
    db: Session,
    *,
    username: str,
    display_name: str,
    department: str,
    role: UserRole,
    password: str,
    actor_name: str,
    actor_user_id: int | None,
) -> User:
    password_hash = hash_password(password)
    user = User(
        username=username.lower(),
        display_name=display_name,
        department=department,
        role=role,
        password_hash=password_hash,
        is_active=True,
        token_version=0,
    )
    try:
        with transaction(db):
            db.add(user)
            db.flush()
            record_event(
                db,
                action=AuditAction.USER_CREATED,
                actor_type=ActorType.USER,
                actor_name=actor_name,
                actor_user_id=actor_user_id,
                details={
                    "target_user_id": user.id,
                    "target_username": user.username,
                    "role": user.role.value,
                },
            )
    except IntegrityError as exc:
        db.rollback()
        raise UsernameConflictError("用户名已存在") from exc
    except SQLAlchemyError:
        db.rollback()
        logger.exception("创建用户失败")
        raise
    return user


def update_user(
    db: Session,
    *,
    user_id: int,
    display_name: str | None,
    department: str | None,
    role: UserRole | None,
    is_active: bool | None,
    actor_name: str,
    actor_user_id: int,
) -> User:
    user = get_user(db, user_id)
    next_role = role if role is not None else user.role
    next_active = is_active if is_active is not None else user.is_active
    removing_admin = (
        user.role == UserRole.ADMIN
        and user.is_active
        and (next_role != UserRole.ADMIN or not next_active)
    )
    if removing_admin:
        active_admins = int(
            db.scalar(
                select(func.count())
                .select_from(User)
                .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
            )
            or 0
        )
        if active_admins <= 1:
            raise LastAdminProtectedError("不能禁用或降级最后一个有效管理员")

    changes: dict[str, object] = {}
    if display_name is not None and display_name != user.display_name:
        changes["display_name"] = {"from": user.display_name, "to": display_name}
        user.display_name = display_name
    if department is not None and department != user.department:
        changes["department"] = {"from": user.department, "to": department}
        user.department = department
    if role is not None and role != user.role:
        changes["role"] = {"from": user.role.value, "to": role.value}
        user.role = role
    if is_active is not None and is_active != user.is_active:
        changes["is_active"] = {"from": user.is_active, "to": is_active}
        user.is_active = is_active
    if not changes:
        return user
    if role is not None or is_active is not None:
        user.token_version += 1

    try:
        with transaction(db):
            record_event(
                db,
                action=AuditAction.USER_UPDATED,
                actor_type=ActorType.USER,
                actor_name=actor_name,
                actor_user_id=actor_user_id,
                details={
                    "target_user_id": user.id,
                    "target_username": user.username,
                    "changes": changes,
                },
            )
    except SQLAlchemyError:
        db.rollback()
        logger.exception("更新用户失败")
        raise
    return user
