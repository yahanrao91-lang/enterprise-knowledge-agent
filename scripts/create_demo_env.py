"""创建隔离的作品集演示环境。

- 复制正式数据库、Chroma 目录与知识文件到 `.demo/`；
- 生成独立 JWT 密钥；
- 仅在演示库中创建一个随机密码的管理员账号；
- 生成两个 PowerShell 启动脚本。

不会修改 `data/app.db`、正式 Chroma 目录或正式 `.env`。
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = PROJECT_ROOT / ".demo"
SOURCE_DB = PROJECT_ROOT / "data" / "app.db"
SOURCE_CHROMA = PROJECT_ROOT / "data" / "chroma"
SOURCE_KNOWLEDGE = PROJECT_ROOT / "data" / "knowledge"
DEMO_DB = DEMO_DIR / "data" / "app.db"
DEMO_CHROMA = DEMO_DIR / "data" / "chroma"
DEMO_KNOWLEDGE = DEMO_DIR / "data" / "knowledge"
DEMO_JWT_FILE = DEMO_DIR / "jwt_secret.txt"
CREDENTIALS_FILE = DEMO_DIR / "credentials.txt"
DEMO_USERNAME = "demo_admin"
BACKEND_PORT = 8020
FRONTEND_PORT = 8520


def _prepare_dirs(force: bool) -> None:
    if DEMO_DIR.exists():
        if not force:
            raise SystemExit(
                f"{DEMO_DIR} 已存在。如需重建请加 --force（会删除 .demo/，不影响 data/）。"
            )
        shutil.rmtree(DEMO_DIR)
    for path in (DEMO_DIR / "data", DEMO_CHROMA, DEMO_KNOWLEDGE):
        path.mkdir(parents=True, exist_ok=True)


def _copy_database() -> None:
    if not SOURCE_DB.exists():
        raise SystemExit(f"找不到 {SOURCE_DB}")
    with sqlite3.connect(SOURCE_DB) as source, sqlite3.connect(DEMO_DB) as target:
        source.backup(target)
    # 文档存储路径相对项目根目录解析；副本必须改指向 .demo/ 下的文件，
    # 否则一致性检查会误报「原文件缺失」。
    with sqlite3.connect(DEMO_DB) as target:
        target.execute(
            "UPDATE documents SET storage_path = '.demo/' || storage_path "
            "WHERE storage_path LIKE 'data/knowledge/uploads/%'"
        )
        target.commit()


def _copy_knowledge() -> None:
    if SOURCE_CHROMA.exists():
        shutil.copytree(SOURCE_CHROMA, DEMO_CHROMA, dirs_exist_ok=True)
    else:
        raise SystemExit(f"找不到 {SOURCE_CHROMA}")
    if SOURCE_KNOWLEDGE.exists():
        shutil.copytree(SOURCE_KNOWLEDGE, DEMO_KNOWLEDGE, dirs_exist_ok=True)
    else:
        raise SystemExit(f"找不到 {SOURCE_KNOWLEDGE}")


def _write_launchers(jwt_secret: str) -> None:
    backend = DEMO_DIR / "start_backend.ps1"
    frontend = DEMO_DIR / "start_frontend.ps1"
    backend.write_text(
        f"""# 演示后端（自动生成，勿提交）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$demo = Join-Path $root ".demo"
$env:DATABASE_URL = "sqlite:///" + ((Join-Path $demo "data\\app.db").Replace("\\", "/"))
$env:CHROMA_DIR = (Join-Path $demo "data\\chroma")
$env:KNOWLEDGE_DIR = (Join-Path $demo "data\\knowledge")
$env:KNOWLEDGE_UPLOAD_DIR = (Join-Path $demo "data\\knowledge\\uploads")
$env:JWT_SECRET_KEY = (Get-Content (Join-Path $demo "jwt_secret.txt") -Raw).Trim()
$env:ENVIRONMENT = "demo"
$env:LOG_TO_FILE = "false"
Set-Location $root
& ".venv\\Scripts\\python.exe" -m uvicorn enterprise_knowledge_agent.api.main:app `
  --host 127.0.0.1 --port {BACKEND_PORT}
""",
        encoding="utf-8",
    )
    frontend.write_text(
        f"""# 演示前端（自动生成，勿提交）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:EKA_API_BASE_URL = "http://127.0.0.1:{BACKEND_PORT}/api/v1"
Set-Location $root
& ".venv\\Scripts\\python.exe" -m streamlit run frontend/app.py `
  --server.address 127.0.0.1 --server.port {FRONTEND_PORT}
""",
        encoding="utf-8",
    )
    # 密码与密钥文件不提交；在 Windows 上尽量收紧 ACL 不在本脚本范围内
    DEMO_JWT_FILE.write_text(jwt_secret, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="创建隔离演示环境")
    parser.add_argument("--force", action="store_true", help="删除并重建 .demo/")
    args = parser.parse_args()

    _prepare_dirs(args.force)
    _copy_database()
    _copy_knowledge()

    jwt_secret = secrets.token_urlsafe(48)
    demo_url = f"sqlite:///{DEMO_DB.as_posix()}"
    os.environ["DATABASE_URL"] = demo_url
    os.environ["CHROMA_DIR"] = str(DEMO_CHROMA)
    os.environ["KNOWLEDGE_DIR"] = str(DEMO_KNOWLEDGE)
    os.environ["KNOWLEDGE_UPLOAD_DIR"] = str(DEMO_KNOWLEDGE / "uploads")
    os.environ["JWT_SECRET_KEY"] = jwt_secret
    os.environ["LOG_TO_FILE"] = "false"
    sys.path.insert(0, str(PROJECT_ROOT))

    from enterprise_knowledge_agent.auth.service import create_user
    from enterprise_knowledge_agent.db.session import (
        build_engine,
        create_session_factory,
        init_db,
    )
    from enterprise_knowledge_agent.models.enums import UserRole

    engine = build_engine(demo_url)
    init_db(engine)
    factory = create_session_factory(engine)
    password = secrets.token_urlsafe(15)
    with factory() as db:
        create_user(
            db,
            username=DEMO_USERNAME,
            display_name="演示管理员",
            department="IT 服务台",
            role=UserRole.ADMIN,
            password=password,
            actor_name="演示环境初始化",
            actor_user_id=None,
        )
        db.commit()

    _write_launchers(jwt_secret)
    CREDENTIALS_FILE.write_text(
        "仅用于本地隔离演示环境，请勿提交或用于真实系统。\n"
        f"用户名：{DEMO_USERNAME}\n"
        f"密码：{password}\n"
        f"登录地址：http://127.0.0.1:{FRONTEND_PORT}\n",
        encoding="utf-8",
    )

    with sqlite3.connect(DEMO_DB) as con:
        counts = {
            table: con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "tickets",
                "ticket_comments",
                "audit_events",
                "documents",
                "document_chunks",
                "users",
            )
        }
    print(f"演示环境已创建：{DEMO_DIR}")
    print(f"演示账号：{DEMO_USERNAME}（密码见 {CREDENTIALS_FILE}）")
    print(f"演示数据：{counts}")
    print(f"启动后端：powershell -ExecutionPolicy Bypass -File {DEMO_DIR / 'start_backend.ps1'}")
    print(f"启动前端：powershell -ExecutionPolicy Bypass -File {DEMO_DIR / 'start_frontend.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
