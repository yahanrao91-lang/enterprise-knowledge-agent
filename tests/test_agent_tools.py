"""工具注册表、参数校验与业务适配测试。"""

from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.agent.exceptions import ToolValidationError, UnknownToolError
from enterprise_knowledge_agent.agent.tools.context import ToolContext, ToolExecutionFailure
from enterprise_knowledge_agent.agent.tools.registry import build_default_registry
from enterprise_knowledge_agent.agent.tools.schemas import (
    AddTicketCommentArgs,
    CreateTicketArgs,
    GetTicketArgs,
    ListTicketsArgs,
    SearchKnowledgeArgs,
    TransitionTicketArgs,
)
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction
from enterprise_knowledge_agent.models.ticket import Ticket

TICKET = {
    "title": "VPN 连不上",
    "description": "客户端提示连接超时，已重启电脑。",
    "category": "VPN",
    "priority": "HIGH",
}


def _registry() -> Any:
    return build_default_registry()


def _ctx(env: Any, db: Session) -> ToolContext:
    service = env.service_factory(db)
    return ToolContext(db=db, knowledge_service=service.knowledge_service, actor=env.principal)


def _create_ticket(env: Any, **overrides: Any) -> dict[str, Any]:
    response = env.client.post("/api/v1/tickets", json={**TICKET, **overrides})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _ingest(env: Any, content: str, filename: str = "vpn-guide.md") -> None:
    with env.session_factory() as db:
        service = env.service_factory(db).knowledge_service
        service.ingest_upload(
            filename=filename,
            content=content.encode("utf-8"),
            title="VPN 使用指南",
            category="VPN",
            department="IT",
        )


def test_registry_contains_exact_whitelist() -> None:
    registry = _registry()

    assert {spec.name for spec in registry.all()} == {
        "search_knowledge",
        "get_ticket",
        "list_tickets",
        "create_ticket",
        "add_ticket_comment",
        "transition_ticket",
    }
    assert len(registry) == 6
    assert {spec.name for spec in registry.all() if spec.is_write} == {
        "create_ticket",
        "add_ticket_comment",
        "transition_ticket",
    }
    with pytest.raises(UnknownToolError):
        registry.get("run_sql")


def test_function_schemas_have_strict_parameters() -> None:
    registry = _registry()
    schemas = {item["function"]["name"]: item for item in registry.function_schemas()}

    for schema in schemas.values():
        assert schema["type"] == "function"
        parameters = schema["function"]["parameters"]
        assert parameters["type"] == "object"
        assert parameters.get("additionalProperties") is False

    # 身份字段绝不能出现在模型可见的 Schema 中
    assert set(schemas["create_ticket"]["function"]["parameters"]["required"]) == {
        "title",
        "description",
    }
    create_properties = schemas["create_ticket"]["function"]["parameters"]["properties"]
    assert "requester_name" not in create_properties
    assert "requester_department" not in create_properties
    comment_properties = schemas["add_ticket_comment"]["function"]["parameters"]["properties"]
    assert "author_name" not in comment_properties
    assert "author_type" not in comment_properties


@pytest.mark.parametrize(
    ("tool_name", "raw"),
    [
        ("search_knowledge", "not-json"),
        ("search_knowledge", "[]"),
        ("search_knowledge", '{"query":"VPN","top_k":99}'),
        ("search_knowledge", '{"query":"VPN","unknown":"x"}'),
        ("search_knowledge", '{"query":"VPN","top_k":NaN}'),
        ("get_ticket", '{"ticket_no":"lowercase"}'),
        ("create_ticket", '{"title":"x"}'),
        ("transition_ticket", '{"ticket_no":"TK-20260101-0001","to_status":"BOGUS"}'),
    ],
)
def test_argument_validation_rejects_bad_input(tool_name: str, raw: str) -> None:
    registry = _registry()

    with pytest.raises(ToolValidationError):
        registry.validate_arguments(registry.get(tool_name), raw)


def test_argument_validation_rejects_oversized_payload() -> None:
    registry = _registry()

    with pytest.raises(ToolValidationError):
        registry.validate_arguments(registry.get("search_knowledge"), "x" * 9000)


def test_valid_arguments_are_canonicalized() -> None:
    registry = _registry()

    args, canonical = registry.validate_arguments(
        registry.get("search_knowledge"), '{"top_k":2,"query":"  VPN 连不上  "}'
    )

    assert args.query == "VPN 连不上"
    assert canonical == '{"category":null,"query":"VPN 连不上","top_k":2}'


def test_search_tool_returns_real_citations(agent_env: Any) -> None:
    _ingest(agent_env, "# VPN 指南\n\nVPN 连接失败时请先重启客户端并检查账号状态。")
    with agent_env.session_factory() as db:
        ctx = _ctx(agent_env, db)
        outcome = (
            _registry()
            .get("search_knowledge")
            .prepare(ctx, SearchKnowledgeArgs(query="VPN 连接失败", top_k=3))
        )

    assert outcome.data["status"] == "ok"
    assert outcome.data["results"]
    citation = outcome.data["results"][0]["citation"]
    assert "#chunk-" in citation
    assert ctx.sources[0]["citation"] == citation


def test_get_ticket_tool_resolves_by_ticket_no(agent_env: Any) -> None:
    ticket = _create_ticket(agent_env)
    with agent_env.session_factory() as db:
        ctx = _ctx(agent_env, db)
        outcome = (
            _registry().get("get_ticket").prepare(ctx, GetTicketArgs(ticket_no=ticket["ticket_no"]))
        )

    assert outcome.data["ticket_no"] == ticket["ticket_no"]
    assert outcome.data["status"] == "NEW"
    assert outcome.data["comments"] == []


def test_get_ticket_tool_reports_missing_ticket(agent_env: Any) -> None:
    with agent_env.session_factory() as db:
        ctx = _ctx(agent_env, db)
        with pytest.raises(ToolExecutionFailure) as exc_info:
            _registry().get("get_ticket").prepare(ctx, GetTicketArgs(ticket_no="TK-20990101-9999"))

    assert exc_info.value.code == "TICKET_NOT_FOUND"


def test_list_tickets_tool_filters(agent_env: Any) -> None:
    _create_ticket(agent_env, priority="HIGH")
    _create_ticket(agent_env, title="打印机卡纸", category="PRINTER", priority="LOW")
    with agent_env.session_factory() as db:
        ctx = _ctx(agent_env, db)
        outcome = (
            _registry().get("list_tickets").prepare(ctx, ListTicketsArgs(priority="HIGH", limit=10))
        )

    assert outcome.data["total"] == 1
    assert outcome.data["items"][0]["priority"] == "HIGH"


def test_create_ticket_prepare_never_writes(agent_env: Any) -> None:
    with agent_env.session_factory() as db:
        before = db.scalar(select(func.count()).select_from(Ticket))
        ctx = _ctx(agent_env, db)
        outcome = (
            _registry()
            .get("create_ticket")
            .prepare(
                ctx,
                CreateTicketArgs(
                    title="新电脑申请",
                    description="需要一台开发笔记本。",
                    category="ASSET",
                    priority="NORMAL",
                ),
            )
        )
        after = db.scalar(select(func.count()).select_from(Ticket))
        pending = db.scalar(select(func.count()).select_from(PendingAgentAction))

    assert outcome.requires_confirmation is True
    assert outcome.preview["action"] == "create_ticket"
    # 预览中的身份字段来自服务端认证身份
    assert outcome.preview["fields"]["requester_name"] == "测试员工"
    assert outcome.preview["fields"]["requester_department"] == "测试部"
    assert before == after == 0
    assert pending == 0


def test_add_comment_prepare_never_writes(agent_env: Any) -> None:
    ticket = _create_ticket(agent_env)
    with agent_env.session_factory() as db:
        ctx = _ctx(agent_env, db)
        outcome = (
            _registry()
            .get("add_ticket_comment")
            .prepare(
                ctx,
                AddTicketCommentArgs(
                    ticket_no=ticket["ticket_no"],
                    content="补充：已经尝试重装客户端。",
                ),
            )
        )
        refreshed = db.scalar(select(Ticket).where(Ticket.ticket_no == ticket["ticket_no"]))
        comments = list(refreshed.comments) if refreshed else []

    assert outcome.requires_confirmation is True
    assert outcome.preview["fields"]["current_status"] == "NEW"
    assert outcome.preview["fields"]["author_name"] == "测试员工"
    assert comments == []


def test_transition_prepare_uses_state_machine(agent_env: Any) -> None:
    ticket = _create_ticket(agent_env)
    with agent_env.session_factory() as db:
        ctx = _ctx(agent_env, db)
        with pytest.raises(ToolExecutionFailure) as exc_info:
            _registry().get("transition_ticket").prepare(
                ctx,
                TransitionTicketArgs(ticket_no=ticket["ticket_no"], to_status="WAITING_USER"),
            )

    assert exc_info.value.code == "INVALID_TRANSITION"
    assert exc_info.value.details["from_status"] == "NEW"
