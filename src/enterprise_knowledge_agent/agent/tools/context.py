"""工具运行时上下文与结果结构。"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.knowledge.service import KnowledgeService


class ToolExecutionFailure(Exception):
    """工具参数合法但业务执行失败（不包含堆栈或敏感信息）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)


@dataclass
class ToolContext:
    """一次请求内共享的数据库、RAG 服务、当前认证身份和服务端来源收集器。

    actor 只能由 FastAPI 认证依赖注入，绝不能来自模型参数或请求体。
    """

    db: Session
    knowledge_service: KnowledgeService
    actor: Principal
    sources: list[dict[str, Any]] = field(default_factory=list)
    _source_keys: set[str] = field(default_factory=set, repr=False)

    def add_source(self, source: dict[str, Any]) -> None:
        key = str(source.get("citation") or "")
        if not key:
            key = f"{source.get('document_code')}:{source.get('chunk_uid')}"
        if key in self._source_keys:
            return
        self._source_keys.add(key)
        self.sources.append(source)


@dataclass(frozen=True)
class ToolOutcome:
    """工具准备/执行结果。

    requires_confirmation=True 时不会写业务表，只返回预览。
    """

    data: dict[str, Any]
    requires_confirmation: bool = False
    preview: dict[str, Any] | None = None
