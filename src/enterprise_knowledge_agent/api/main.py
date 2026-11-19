"""FastAPI 应用入口。

启动：uvicorn enterprise_knowledge_agent.api.main:app --reload
文档：http://127.0.0.1:8000/docs
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from enterprise_knowledge_agent.api.errors import register_exception_handlers
from enterprise_knowledge_agent.api.routes import admin, agent, auth, health, knowledge, tickets
from enterprise_knowledge_agent.core.config import Settings, get_settings
from enterprise_knowledge_agent.core.logging import configure_logging
from enterprise_knowledge_agent.db.migrations import upgrade_database

logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {"name": "系统", "description": "服务健康检查"},
    {
        "name": "认证",
        "description": "本地账号登录、当前用户信息、修改密码与退出登录",
    },
    {
        "name": "工单",
        "description": "IT 服务工单的创建、查询、评论、状态流转与审计（按登录身份隔离）",
    },
    {
        "name": "知识库",
        "description": "本地 RAG 知识文档上传、索引、混合检索与一致性检查（写操作仅管理员）",
    },
    {
        "name": "Agent",
        "description": "DeepSeek 工具调用 Agent、会话审计与待确认写操作（会话按用户隔离）",
    },
    {
        "name": "管理员",
        "description": "用户管理、统计信息与全局审计查询（仅 ADMIN）",
    },
]


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """应用工厂，便于测试或后续扩展（如注入不同配置）。"""
    cfg = app_settings or get_settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        upgrade_database()
        logger.info(
            "服务启动 name=%s version=%s env=%s",
            cfg.app_name,
            cfg.app_version,
            cfg.environment,
        )
        yield
        logger.info("服务已停止")

    application = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "企业 IT 服务工单、本地 RAG 知识库与 DeepSeek 工具调用 Agent 后端（第四阶段）。"
            "所有业务接口要求 Bearer JWT 登录；角色与账号状态在每次请求时从数据库重新读取，"
            "权限由后端强制执行，前端菜单隐藏不构成安全边界。\n\n"
            "Agent 可检索知识库并查询工单；创建工单、添加评论、状态流转等写操作"
            "必须先形成待确认操作，通过独立确认接口由操作所属用户确认后执行，模型不能直接写入。\n\n"
            "**说明**：当前为本地单机演示版本，使用本地账号体系，不是企业 SSO 或生产部署方案。"
        ),
        openapi_tags=OPENAPI_TAGS,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    application.include_router(health.router, prefix=cfg.api_v1_prefix)
    application.include_router(auth.router, prefix=cfg.api_v1_prefix)
    application.include_router(admin.router, prefix=cfg.api_v1_prefix)
    application.include_router(tickets.router, prefix=cfg.api_v1_prefix)
    application.include_router(knowledge.router, prefix=cfg.api_v1_prefix)
    application.include_router(agent.router, prefix=cfg.api_v1_prefix)
    register_exception_handlers(application)
    return application


app = create_app()
