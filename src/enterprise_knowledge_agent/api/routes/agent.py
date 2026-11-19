"""AI Agent HTTP 接口。

确认接口是独立 HTTP 调用，绝不从模型文本推断「用户已确认」。
所有接口都要求登录；会话与待确认操作按当前用户隔离。
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent.dependencies import (
    get_agent_confirm_service,
    get_agent_read_service,
    get_agent_service,
)
from enterprise_knowledge_agent.agent.schemas import (
    AgentCancelResponse,
    AgentChatRequest,
    AgentChatResponse,
    AgentConfirmResponse,
    AgentMessagesRead,
    AgentSessionList,
    AgentSessionRead,
    AgentStatusRead,
)
from enterprise_knowledge_agent.agent.service import AgentService
from enterprise_knowledge_agent.api.schemas import ApiResponse
from enterprise_knowledge_agent.audit.service import record_event
from enterprise_knowledge_agent.auth.dependencies import CurrentUser
from enterprise_knowledge_agent.auth.principal import Principal
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.models.enums import ActorType, AuditAction

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent", tags=["Agent"])

ChatServiceDep = Annotated[AgentService, Depends(get_agent_service)]
ConfirmServiceDep = Annotated[AgentService, Depends(get_agent_confirm_service)]
ReadServiceDep = Annotated[AgentService, Depends(get_agent_read_service)]
DbSession = Annotated[Session, Depends(get_db)]

_UUID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
SessionId = Annotated[
    str, Path(min_length=36, max_length=36, pattern=_UUID_PATTERN, description="会话 ID")
]
ActionId = Annotated[
    str, Path(min_length=36, max_length=36, pattern=_UUID_PATTERN, description="待确认操作 ID")
]


def _audit(db: Session, user: Principal, action: AuditAction, details: dict) -> None:
    """Agent 操作审计；审计失败不影响已完成的业务结果。"""
    try:
        record_event(
            db,
            action=action,
            actor_type=ActorType.USER,
            actor_name=user.display_name,
            actor_user_id=user.user_id,
            details=details,
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("Agent 审计写入失败 action=%s", action.value)


@router.post(
    "/chat",
    response_model=ApiResponse[AgentChatResponse],
    summary="与 IT 助手对话",
    description=(
        "模型可调用白名单工具检索知识库或查询工单。写操作只会生成待确认操作，不会被模型直接执行。"
        "请求人身份由当前登录用户注入，请求体不能指定。"
    ),
    responses={
        401: {"description": "未登录或令牌无效"},
        503: {"description": "Agent 未启用或未配置 DeepSeek API Key"},
        504: {"description": "模型请求超时"},
    },
)
def chat(
    payload: AgentChatRequest,
    service: ChatServiceDep,
    user: CurrentUser,
    db: DbSession,
) -> ApiResponse[AgentChatResponse]:
    result = service.chat(payload)
    _audit(
        db,
        user,
        AuditAction.AGENT_CHAT,
        {
            "session_id": result.session_id,
            "status": result.status,
            "pending_action_id": (result.pending_action or {}).get("action_id"),
        },
    )
    return ApiResponse(
        data=AgentChatResponse(
            session_id=result.session_id,
            reply=result.reply,
            status=result.status,
            sources=result.sources,
            pending_action=result.pending_action,
            tool_events=result.tool_events,
        )
    )


@router.get(
    "/status",
    response_model=ApiResponse[AgentStatusRead],
    summary="Agent 运行状态",
    description="只暴露启用状态、供应商名称、模型名与轮次上限，不暴露密钥或环境变量。",
)
def status(user: CurrentUser) -> ApiResponse[AgentStatusRead]:
    cfg = get_settings()
    return ApiResponse(
        data=AgentStatusRead(
            enabled=cfg.agent_enabled,
            provider_configured=cfg.agent_provider_configured,
            provider_name="deepseek",
            model_name=cfg.deepseek_model,
            max_tool_rounds=cfg.agent_max_tool_rounds,
        )
    )


@router.get(
    "/sessions",
    response_model=ApiResponse[AgentSessionList],
    summary="查询当前用户的 Agent 会话",
    description="只返回当前登录用户自己的会话，按更新时间倒序。",
)
def list_sessions(
    service: ReadServiceDep,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApiResponse[AgentSessionList]:
    return ApiResponse(data=service.list_sessions(limit=limit, offset=offset))


@router.get(
    "/sessions/{session_id}",
    response_model=ApiResponse[AgentSessionRead],
    summary="查询 Agent 会话",
    responses={404: {"description": "会话不存在或不属于当前用户"}},
)
def get_session(
    session_id: SessionId, service: ReadServiceDep, user: CurrentUser
) -> ApiResponse[AgentSessionRead]:
    return ApiResponse(data=service.get_session(session_id))


@router.get(
    "/sessions/{session_id}/messages",
    response_model=ApiResponse[AgentMessagesRead],
    summary="查询会话消息与工具审计",
    description="返回用户问题、助手回复、工具请求、确认请求与执行结果，但不返回内部推理。",
    responses={404: {"description": "会话不存在或不属于当前用户"}},
)
def get_messages(
    session_id: SessionId, service: ReadServiceDep, user: CurrentUser
) -> ApiResponse[AgentMessagesRead]:
    return ApiResponse(data=service.get_messages(session_id))


@router.post(
    "/actions/{action_id}/confirm",
    response_model=ApiResponse[AgentConfirmResponse],
    summary="确认并执行待处理写操作",
    description=(
        "只有 PENDING 且未过期的操作会被执行一次；重复确认返回原执行结果或明确状态。"
        "参数 hash 不一致时会拒绝执行。只能确认自己会话中的操作。"
    ),
    responses={
        404: {"description": "待确认操作不存在或不属于当前用户"},
        409: {"description": "操作已过期、已取消、已失败或状态冲突"},
    },
)
def confirm(
    action_id: ActionId,
    service: ConfirmServiceDep,
    user: CurrentUser,
    db: DbSession,
) -> ApiResponse[AgentConfirmResponse]:
    result = service.confirm(action_id)
    _audit(
        db,
        user,
        AuditAction.AGENT_ACTION_CONFIRMED,
        {
            "session_id": result.session_id,
            "action_id": result.action_id,
            "status": result.status,
        },
    )
    return ApiResponse(
        data=AgentConfirmResponse(
            session_id=result.session_id,
            action_id=result.action_id,
            status=result.status,
            reply=result.reply,
            result=result.result,
            sources=result.sources,
            pending_action=result.pending_action,
            tool_events=result.tool_events,
        )
    )


@router.post(
    "/actions/{action_id}/cancel",
    response_model=ApiResponse[AgentCancelResponse],
    summary="取消待处理写操作",
    responses={409: {"description": "操作已过期或已执行"}},
)
def cancel(
    action_id: ActionId,
    service: ConfirmServiceDep,
    user: CurrentUser,
    db: DbSession,
) -> ApiResponse[AgentCancelResponse]:
    session_id, resolved_id, action_status = service.cancel(action_id)
    _audit(
        db,
        user,
        AuditAction.AGENT_ACTION_CANCELLED,
        {
            "session_id": session_id,
            "action_id": resolved_id,
            "status": action_status,
        },
    )
    return ApiResponse(
        data=AgentCancelResponse(
            session_id=session_id,
            action_id=resolved_id,
            status=action_status,
            reply="已取消待确认操作，未写入任何业务数据。"
            if action_status == "CANCELLED"
            else "待确认操作已取消。",
        )
    )
