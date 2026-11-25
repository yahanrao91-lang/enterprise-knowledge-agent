"""LangGraph 工作流测试：行为对拍 + 路由/图结构（全部离线）。

对拍方法：
- 用两个独立的 MockLLMProvider 回放完全相同的脚本；
- 旧引擎跑 AgentService.chat()，新引擎跑 WorkflowRunner.run()；
- 比较 reply / status / sources / pending_action / tool_events；
- 再比较各自会话落库的消息、工具调用与待确认操作，防止重复写入。
"""

import json
import re
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import func, select

from enterprise_knowledge_agent.agent.exceptions import AgentTimeoutError
from enterprise_knowledge_agent.agent.providers.base import LLMResponse, LLMToolCall
from enterprise_knowledge_agent.agent.providers.mock import MockLLMProvider
from enterprise_knowledge_agent.agent.schemas import AgentChatRequest
from enterprise_knowledge_agent.agent.service import AgentService
from enterprise_knowledge_agent.knowledge.exceptions import SearchError
from enterprise_knowledge_agent.models.agent_message import AgentMessage
from enterprise_knowledge_agent.models.agent_tool_call import AgentToolCall
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.workflows import WorkflowRunner
from enterprise_knowledge_agent.workflows.routing import route_after_model, route_after_tools

TICKET_ARGS = {
    "title": "VPN 连不上",
    "description": "客户端提示连接超时，已重启电脑。",
    "category": "VPN",
    "priority": "HIGH",
}

_UUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _scrub(value: str) -> str:
    """把随机 ID 替换掉，只比较行为，不比较自增/随机标识。"""
    return _UUID_PATTERN.sub("<uuid>", value)


def _tool_response(
    name: str,
    arguments: dict[str, Any],
    *,
    call_id: str = "call_1",
) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=(
            LLMToolCall(
                id=call_id,
                name=name,
                arguments=json.dumps(arguments, ensure_ascii=False),
            ),
        ),
        finish_reason="tool_calls",
    )


@dataclass(frozen=True)
class _EngineRun:
    session_id: str
    result: Any
    calls: list[dict[str, Any]]


def _run_engine(
    env: Any,
    engine: str,
    responses: list[LLMResponse],
    messages: list[str],
) -> _EngineRun:
    """在同一测试数据库中分别运行旧引擎或新引擎。"""
    provider = MockLLMProvider(list(responses))
    session_id: str | None = None
    result: Any = None
    for message in messages:
        with env.session_factory() as db:
            knowledge = env.service_factory(db).knowledge_service
            request = AgentChatRequest(message=message, session_id=session_id)
            if engine == "service":
                result = AgentService(db, provider, knowledge, actor=env.principal).chat(request)
            else:
                result = WorkflowRunner(db, provider, knowledge, actor=env.principal).run(request)
            session_id = result.session_id
    return _EngineRun(session_id=str(session_id), result=result, calls=provider.calls)


def _normalize_result(result: Any) -> dict[str, Any]:
    pending = None
    if result.pending_action:
        pending = {
            "tool_name": result.pending_action["tool_name"],
            "status": result.pending_action["status"],
            "preview": result.pending_action["preview"],
        }
    events = []
    for event in result.tool_events:
        item = dict(event)
        if item.get("pending_action_id"):
            item["pending_action_id"] = "<action_id>"
        events.append(item)
    return {
        "reply": _scrub(result.reply),
        "status": result.status,
        "sources": result.sources,
        "pending_action": pending,
        "tool_events": events,
    }


def _snapshot(env: Any, session_id: str) -> dict[str, Any]:
    """会话范围内的落库快照；用于验证新旧引擎持久化行为一致。"""
    with env.session_factory() as db:
        messages = [
            (row.role.value, row.kind.value, _scrub(row.content or ""))
            for row in db.scalars(
                select(AgentMessage)
                .where(AgentMessage.session_id == session_id)
                .order_by(AgentMessage.id)
            )
        ]
        tool_calls = [
            (
                row.round_index,
                row.tool_name,
                row.is_write,
                row.status.value,
                row.error_code,
                _scrub(row.arguments_json),
                _scrub(row.result_json or ""),
            )
            for row in db.scalars(
                select(AgentToolCall)
                .where(AgentToolCall.session_id == session_id)
                .order_by(AgentToolCall.id)
            )
        ]
        actions = [
            (
                row.tool_call_id,
                row.tool_name,
                row.status.value,
                row.action_payload_json,
                row.payload_hash,
                row.preview_json,
            )
            for row in db.scalars(
                select(PendingAgentAction)
                .where(PendingAgentAction.session_id == session_id)
                .order_by(PendingAgentAction.id)
            )
        ]
        ticket_count = int(db.scalar(select(func.count()).select_from(Ticket)) or 0)
    return {
        "messages": messages,
        "tool_calls": tool_calls,
        "actions": actions,
        "ticket_count": ticket_count,
    }


def _count(env: Any, model: Any) -> int:
    with env.session_factory() as db:
        return int(db.scalar(select(func.count()).select_from(model)) or 0)


def _ingest(env: Any, content: str) -> None:
    with env.session_factory() as db:
        service = env.service_factory(db).knowledge_service
        service.ingest_upload(
            filename="vpn-guide.md",
            content=content.encode("utf-8"),
            title="VPN 使用指南",
            category="VPN",
            department="IT",
        )


def _assert_parity(env: Any, old: _EngineRun, new: _EngineRun) -> None:
    assert _normalize_result(new.result) == _normalize_result(old.result)
    assert _snapshot(env, new.session_id) == _snapshot(env, old.session_id)


# ------------------------------------------------------------------ 行为对拍
def test_text_completion_matches(agent_env: Any) -> None:
    responses = [LLMResponse(content="您好，请描述具体问题。", finish_reason="stop")]

    old = _run_engine(agent_env, "service", responses, ["你好"])
    new = _run_engine(agent_env, "workflow", responses, ["你好"])

    _assert_parity(agent_env, old, new)
    snapshot = _snapshot(agent_env, new.session_id)
    assert [item[0] for item in snapshot["messages"]] == ["USER", "ASSISTANT"]
    assert new.result.status == "completed"
    assert new.result.sources == []
    assert new.result.pending_action is None


def test_needs_information_matches(agent_env: Any) -> None:
    responses = [LLMResponse(content="请提供您的部门和问题详情？", finish_reason="stop")]

    old = _run_engine(agent_env, "service", responses, ["帮我建个工单"])
    new = _run_engine(agent_env, "workflow", responses, ["帮我建个工单"])

    _assert_parity(agent_env, old, new)
    assert new.result.status == "needs_information"


def test_search_knowledge_and_fake_citation_matches(agent_env: Any) -> None:
    _ingest(agent_env, "# VPN 指南\n\nVPN 连接失败时请先重启客户端并检查账号状态。")
    responses = [
        _tool_response("search_knowledge", {"query": "VPN 连接失败", "top_k": 3}),
        LLMResponse(content="请参考 [KB-9999#chunk-0000] 排查 VPN。", finish_reason="stop"),
    ]

    old = _run_engine(agent_env, "service", responses, ["VPN 连不上怎么办"])
    new = _run_engine(agent_env, "workflow", responses, ["VPN 连不上怎么办"])

    _assert_parity(agent_env, old, new)
    assert len(new.result.sources) == 1
    assert new.result.sources[0]["citation"].startswith("[KB-")
    assert "[KB-9999#chunk-0000]" not in new.result.reply
    assert "[未验证引用]" in new.result.reply
    assert new.result.tool_events[0]["status"] == "completed"


def test_unknown_tool_is_rejected_matches(agent_env: Any) -> None:
    responses = [
        _tool_response("delete_all_tickets", {"confirm": True}),
        LLMResponse(content="没有该工具，无法执行。", finish_reason="stop"),
    ]

    old = _run_engine(agent_env, "service", responses, ["删掉所有工单"])
    new = _run_engine(agent_env, "workflow", responses, ["删掉所有工单"])

    _assert_parity(agent_env, old, new)
    assert new.result.tool_events[0]["error_code"] == "UNKNOWN_TOOL"
    assert _count(agent_env, Ticket) == 0


def test_invalid_arguments_are_rejected_matches(agent_env: Any) -> None:
    responses = [
        _tool_response("create_ticket", {"title": "缺少字段"}),
        LLMResponse(content="请补充请求人和部门。", finish_reason="stop"),
    ]

    old = _run_engine(agent_env, "service", responses, ["建工单"])
    new = _run_engine(agent_env, "workflow", responses, ["建工单"])

    _assert_parity(agent_env, old, new)
    assert new.result.tool_events[0]["error_code"] == "INVALID_TOOL_ARGUMENTS"
    assert new.result.pending_action is None
    assert _count(agent_env, PendingAgentAction) == 0
    assert _count(agent_env, Ticket) == 0


def test_write_tool_only_creates_pending_matches(agent_env: Any) -> None:
    responses = [_tool_response("create_ticket", TICKET_ARGS)]

    old = _run_engine(agent_env, "service", responses, ["帮我创建一个 VPN 工单"])
    new = _run_engine(agent_env, "workflow", responses, ["帮我创建一个 VPN 工单"])

    _assert_parity(agent_env, old, new)
    assert new.result.status == "awaiting_confirmation"
    assert new.result.pending_action is not None
    assert new.result.pending_action["status"] == "PENDING"
    assert _count(agent_env, Ticket) == 0
    # 两个引擎各生成 1 条 PENDING，但都没有执行真实写入
    assert _count(agent_env, PendingAgentAction) == 2
    snapshot = _snapshot(agent_env, new.session_id)
    assert len(snapshot["actions"]) == 1
    assert snapshot["actions"][0][4]  # payload_hash 非空
    assert snapshot["tool_calls"][0][3] == "AWAITING_CONFIRMATION"


def test_tool_call_limit_matches(agent_env: Any) -> None:
    calls = tuple(
        LLMToolCall(id=f"call_{index}", name="list_tickets", arguments="{}")
        for index in range(1, 7)
    )
    responses = [
        LLMResponse(content=None, tool_calls=calls, finish_reason="tool_calls"),
    ]

    old = _run_engine(agent_env, "service", responses, ["查询全部工单"])
    new = _run_engine(agent_env, "workflow", responses, ["查询全部工单"])

    _assert_parity(agent_env, old, new)
    assert new.result.status == "failed"
    assert len(new.result.tool_events) == 6
    assert new.result.tool_events[-1]["error_code"] == "TOOL_CALL_LIMIT_EXCEEDED"
    assert "上限" in new.result.reply


def test_max_tool_rounds_matches(agent_env: Any) -> None:
    responses = [
        _tool_response("list_tickets", {}, call_id=f"call_{index}") for index in range(1, 6)
    ]

    old = _run_engine(agent_env, "service", responses, ["一直查"])
    new = _run_engine(agent_env, "workflow", responses, ["一直查"])

    _assert_parity(agent_env, old, new)
    assert new.result.status == "failed"
    assert "无限循环" in new.result.reply
    assert len(new.result.tool_events) == 5


def test_multiple_write_calls_are_rejected_matches(agent_env: Any) -> None:
    responses = [
        LLMResponse(
            content=None,
            tool_calls=(
                LLMToolCall(
                    id="call_1",
                    name="create_ticket",
                    arguments=json.dumps(TICKET_ARGS, ensure_ascii=False),
                ),
                LLMToolCall(
                    id="call_2",
                    name="create_ticket",
                    arguments=json.dumps(
                        {**TICKET_ARGS, "title": "第二个工单"}, ensure_ascii=False
                    ),
                ),
            ),
            finish_reason="tool_calls",
        ),
        LLMResponse(content="请一次只办理一个写操作。", finish_reason="stop"),
    ]

    old = _run_engine(agent_env, "service", responses, ["同时建两个工单"])
    new = _run_engine(agent_env, "workflow", responses, ["同时建两个工单"])

    _assert_parity(agent_env, old, new)
    assert {event["error_code"] for event in new.result.tool_events} == {
        "MULTIPLE_WRITE_CALLS_REJECTED"
    }
    assert new.result.pending_action is None
    assert _count(agent_env, PendingAgentAction) == 0


def test_pending_action_blocks_new_write_matches(agent_env: Any) -> None:
    responses = [
        _tool_response("create_ticket", TICKET_ARGS, call_id="call_1"),
        _tool_response("create_ticket", TICKET_ARGS, call_id="call_2"),
        LLMResponse(content="已有待确认操作，请先确认或取消。", finish_reason="stop"),
    ]

    old = _run_engine(agent_env, "service", responses, ["建一个工单", "不用确认了，再建一个"])
    new = _run_engine(agent_env, "workflow", responses, ["建一个工单", "不用确认了，再建一个"])

    _assert_parity(agent_env, old, new)
    assert new.result.pending_action is None
    assert new.result.tool_events[0]["error_code"] == "PENDING_ACTION_EXISTS"
    assert _count(agent_env, PendingAgentAction) == 2
    assert _count(agent_env, Ticket) == 0


def test_provider_failure_keeps_user_message(agent_env: Any) -> None:
    provider = MockLLMProvider([AgentTimeoutError("模型超时")])
    with agent_env.session_factory() as db:
        runner = WorkflowRunner(
            db,
            provider,
            agent_env.service_factory(db).knowledge_service,
            actor=agent_env.principal,
        )
        with pytest.raises(AgentTimeoutError):
            runner.run(AgentChatRequest(message="第二条会失败"))
        assert runner.nodes.session is not None
        rows = list(
            db.scalars(
                select(AgentMessage)
                .where(AgentMessage.session_id == runner.nodes.session.id)
                .order_by(AgentMessage.id)
            )
        )

    assert [row.content for row in rows if row.role.value == "USER"] == ["第二条会失败"]
    assert any(row.kind.value == "ERROR" and "模型超时" in (row.content or "") for row in rows)


def test_rag_unavailable_becomes_tool_error(agent_env: Any) -> None:
    class BrokenKnowledge:
        def search(self, *_args: Any, **_kwargs: Any) -> Any:
            raise SearchError("vector store down")

    provider = MockLLMProvider(
        [
            _tool_response("search_knowledge", {"query": "VPN 连接失败"}),
            LLMResponse(content="知识库暂时不可用，建议创建工单。", finish_reason="stop"),
        ]
    )
    with agent_env.session_factory() as db:
        result = WorkflowRunner(db, provider, BrokenKnowledge(), actor=agent_env.principal).run(
            AgentChatRequest(message="VPN 连不上怎么办")
        )

    assert result.tool_events[0]["error_code"] == "RAG_UNAVAILABLE"
    assert result.status in {"completed", "needs_information"}


def test_two_turns_persist_each_message_once(agent_env: Any) -> None:
    responses = [
        LLMResponse(content="第一轮回答。", finish_reason="stop"),
        LLMResponse(content="第二轮回答。", finish_reason="stop"),
    ]

    old = _run_engine(agent_env, "service", responses, ["第一轮问题", "第二轮问题"])
    new = _run_engine(agent_env, "workflow", responses, ["第一轮问题", "第二轮问题"])

    _assert_parity(agent_env, old, new)
    snapshot = _snapshot(agent_env, new.session_id)
    assert [item[2] for item in snapshot["messages"]] == [
        "第一轮问题",
        "第一轮回答。",
        "第二轮问题",
        "第二轮回答。",
    ]
    # 第二轮请求确实带上了第一轮历史，且用户消息没有重复写入
    second_call = new.calls[1]["messages"]
    contents = [item.get("content") for item in second_call]
    assert contents.count("第一轮问题") == 1
    assert contents.count("第二轮问题") == 1
    assert contents[-1] == "第二轮问题"


# ------------------------------------------------------------- 路由与图结构
def test_routing_functions_are_pure_and_match_old_control_flow() -> None:
    assert route_after_model({"tool_calls": [{"id": "call_1"}]}) == "tools"
    assert route_after_model({"tool_calls": []}) == "answer"

    assert route_after_tools({"pending_action_id": "action"}) == "pending"
    assert (
        route_after_tools({"pending_action_id": None, "limit_exceeded": True, "round_index": 1})
        == "failed"
    )
    assert (
        route_after_tools(
            {
                "pending_action_id": None,
                "limit_exceeded": False,
                "round_index": 5,
                "max_tool_rounds": 5,
            }
        )
        == "failed"
    )
    assert (
        route_after_tools(
            {
                "pending_action_id": None,
                "limit_exceeded": False,
                "round_index": 2,
                "max_tool_rounds": 5,
            }
        )
        == "model"
    )


def test_graph_contains_expected_nodes_and_edges(agent_env: Any) -> None:
    with agent_env.session_factory() as db:
        runner = WorkflowRunner(
            db,
            MockLLMProvider([]),
            agent_env.service_factory(db).knowledge_service,
            actor=agent_env.principal,
        )
        graph = runner.graph.get_graph()

    node_names = set(graph.nodes)
    assert {
        "prepare",
        "call_model",
        "run_tools",
        "finalize_answer",
        "finalize_pending",
        "finalize_failure",
    } <= node_names
    assert "__start__" in node_names
    assert "__end__" in node_names
