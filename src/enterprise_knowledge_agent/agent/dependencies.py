"""Agent FastAPI 依赖。

拆分为三个服务依赖，保证“没有模型密钥也能浏览会话历史/确认已准备好的操作”：
- get_agent_service：对话，必须配置 Provider；
- get_agent_confirm_service：确认/取消，Provider 可选（不可用时只返回执行结果）；
- get_agent_read_service：会话列表/详情/消息，完全不需要 Provider。
"""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent.exceptions import (
    AgentDisabledError,
    AgentNotConfiguredError,
)
from enterprise_knowledge_agent.agent.providers.base import LLMProvider
from enterprise_knowledge_agent.agent.providers.deepseek import DeepSeekProvider
from enterprise_knowledge_agent.agent.service import AgentService
from enterprise_knowledge_agent.auth.dependencies import get_current_user
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.knowledge.dependencies import get_knowledge_service
from enterprise_knowledge_agent.knowledge.service import KnowledgeService


def _build_provider() -> LLMProvider:
    cfg = get_settings()
    # SecretStr 只在构造客户端时取值，不进入日志或异常
    api_key = cfg.deepseek_api_key.get_secret_value() if cfg.deepseek_api_key else ""
    return DeepSeekProvider(
        api_key=api_key,
        base_url=cfg.deepseek_base_url,
        model=cfg.deepseek_model,
        timeout_seconds=cfg.agent_llm_timeout_seconds,
        max_retries=cfg.agent_llm_max_retries,
    )


@lru_cache
def get_llm_provider() -> LLMProvider:
    """懒加载真实 Provider；测试通过 dependency_overrides 注入 Mock。"""
    cfg = get_settings()
    if not cfg.agent_enabled:
        raise AgentDisabledError("Agent 功能当前已关闭（AGENT_ENABLED=false）")
    if not cfg.agent_provider_configured:
        raise AgentNotConfiguredError(
            "未配置 DEEPSEEK_API_KEY，无法调用模型；请在本机 .env 中配置后重启服务"
        )
    return _build_provider()


def get_optional_llm_provider() -> LLMProvider | None:
    """未启用或未配置时返回 None，而不是抛出 503。"""
    cfg = get_settings()
    if not cfg.agent_enabled or not cfg.agent_provider_configured:
        return None
    return _build_provider()


def get_agent_service(
    db: Annotated[Session, Depends(get_db)],
    knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    provider: Annotated[LLMProvider, Depends(get_llm_provider)],
    user: Annotated[Principal, Depends(get_current_user)],
) -> AgentService:
    return AgentService(db, provider, knowledge_service, actor=user)


def get_agent_confirm_service(
    db: Annotated[Session, Depends(get_db)],
    knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    provider: Annotated[LLMProvider | None, Depends(get_optional_llm_provider)],
    user: Annotated[Principal, Depends(get_current_user)],
) -> AgentService:
    return AgentService(db, provider, knowledge_service, actor=user)


def get_agent_read_service(
    db: Annotated[Session, Depends(get_db)],
    knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    user: Annotated[Principal, Depends(get_current_user)],
) -> AgentService:
    return AgentService(db, None, knowledge_service, actor=user)
