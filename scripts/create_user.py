"""交互式创建本地账号。

用法：python scripts/create_user.py
- 使用 getpass 输入密码，不回显、不落盘、不写入日志；
- 密码至少 12 位，由 Argon2id 哈希后保存；
- 用户名冲突会拒绝创建。

不要在命令行参数或环境变量里传递明文密码。
"""

from __future__ import annotations

import getpass
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

import enterprise_knowledge_agent.models  # noqa: E402,F401 - 注册 ORM 表
from enterprise_knowledge_agent.auth import service as auth_service  # noqa: E402
from enterprise_knowledge_agent.auth.exceptions import (  # noqa: E402
    UsernameConflictError,
)
from enterprise_knowledge_agent.auth.passwords import PASSWORD_MIN_LENGTH  # noqa: E402
from enterprise_knowledge_agent.db.session import SessionLocal, init_db  # noqa: E402
from enterprise_knowledge_agent.models.enums import UserRole  # noqa: E402

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
_ROLE_CHOICES = {
    "1": UserRole.EMPLOYEE,
    "2": UserRole.IT_SUPPORT,
    "3": UserRole.ADMIN,
}
_ROLE_LABELS = {
    "1": "员工（EMPLOYEE）",
    "2": "IT 支持（IT_SUPPORT）",
    "3": "管理员（ADMIN）",
}


def _prompt_username() -> str:
    while True:
        username = input("用户名（3-32 位字母、数字、点、下划线或横线）：").strip()
        if not _USERNAME_RE.fullmatch(username):
            print("用户名格式不正确，请重新输入。")
            continue
        with SessionLocal() as db:
            if auth_service.find_user_by_username(db, username) is not None:
                print("用户名已存在，请更换。")
                continue
        return username.lower()


def _prompt_text(label: str, *, max_length: int) -> str:
    while True:
        value = input(f"{label}：").strip()
        if not value:
            print(f"{label}不能为空。")
            continue
        if len(value) > max_length:
            print(f"{label}不能超过 {max_length} 个字符。")
            continue
        return value


def _prompt_role() -> UserRole:
    print("\n选择角色：")
    for key, label in _ROLE_LABELS.items():
        print(f"  {key}. {label}")
    while True:
        choice = input("输入序号 [1-3]：").strip()
        if choice in _ROLE_CHOICES:
            return _ROLE_CHOICES[choice]
        print("请输入 1、2 或 3。")


def _prompt_password() -> str:
    while True:
        password = getpass.getpass(f"密码（至少 {PASSWORD_MIN_LENGTH} 位）：")
        if len(password) < PASSWORD_MIN_LENGTH:
            print(f"密码长度不能少于 {PASSWORD_MIN_LENGTH} 位。")
            continue
        confirm = getpass.getpass("再次输入密码：")
        if password != confirm:
            print("两次输入的密码不一致。")
            continue
        return password


def main() -> int:
    print("创建本地账号（输入内容不会写入命令历史；密码不回显）")
    try:
        # 先确保表存在，否则全新库上的用户名查重会失败
        init_db()
        username = _prompt_username()
        display_name = _prompt_text("显示名", max_length=100)
        department = _prompt_text("部门", max_length=100)
        role = _prompt_role()
        password = _prompt_password()
    except (KeyboardInterrupt, EOFError):
        print("\n已取消。")
        return 1

    try:
        with SessionLocal() as db:
            user = auth_service.create_user(
                db,
                username=username,
                display_name=display_name,
                department=department,
                role=role,
                password=password,
                actor_name="命令行管理员",
                actor_user_id=None,
            )
    except UsernameConflictError:
        print("用户名已存在，未创建账号。")
        return 1
    except ValueError as exc:
        print(f"创建失败：{exc}")
        return 1
    except SQLAlchemyError:
        print("数据库写入失败，请检查数据库状态与迁移是否已执行。")
        return 1

    print(
        f"已创建账号 username={user.username} role={user.role.value} "
        f"display_name={user.display_name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
