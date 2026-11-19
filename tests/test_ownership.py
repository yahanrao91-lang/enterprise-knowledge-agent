"""资源归属：工单、Agent 会话与待确认操作按用户隔离。"""

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from enterprise_knowledge_agent.agent.providers.base import LLMResponse, LLMToolCall
from enterprise_knowledge_agent.models.enums import TicketPriority, TicketStatus
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.models.user import User

TICKET_ARGS = {
    "title": "VPN 连不上",
    "description": "客户端提示连接超时，已重启电脑。",
    "category": "VPN",
    "priority": "HIGH",
}


def _use(env: Any, role: str) -> None:
    env.client.headers["Authorization"] = f"Bearer {env.auth.token(role)}"


def _tool_response(name: str, arguments: dict[str, Any]) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=(
            LLMToolCall(
                id="call_1",
                name=name,
                arguments=json.dumps(arguments, ensure_ascii=False),
            ),
        ),
        finish_reason="tool_calls",
    )


def _count(env: Any, model: Any) -> int:
    with env.session_factory() as db:
        return int(db.scalar(select(func.count()).select_from(model)) or 0)


def test_employee_cannot_read_foreign_agent_session(agent_env) -> None:
    _use(agent_env, "ADMIN")
    agent_env.provider.push(LLMResponse(content="管理员专属回复"))
    session_id = agent_env.client.post("/api/v1/agent/chat", json={"message": "管理员会话"}).json()[
        "data"
    ]["session_id"]

    _use(agent_env, "EMPLOYEE")
    assert agent_env.client.get(f"/api/v1/agent/sessions/{session_id}").status_code == 404
    assert agent_env.client.get(f"/api/v1/agent/sessions/{session_id}/messages").status_code == 404

    sessions = agent_env.client.get("/api/v1/agent/sessions").json()["data"]
    assert sessions["total"] == 0
    assert sessions["items"] == []


def test_agent_session_list_only_contains_own_sessions(agent_env) -> None:
    _use(agent_env, "ADMIN")
    agent_env.provider.push(LLMResponse(content="管理员回复"))
    admin_session = agent_env.client.post(
        "/api/v1/agent/chat", json={"message": "管理员问题"}
    ).json()["data"]["session_id"]

    _use(agent_env, "EMPLOYEE")
    agent_env.provider.push(LLMResponse(content="员工回复"))
    employee_session = agent_env.client.post(
        "/api/v1/agent/chat", json={"message": "员工问题"}
    ).json()["data"]["session_id"]

    employee_list = agent_env.client.get("/api/v1/agent/sessions").json()["data"]
    assert [item["session_id"] for item in employee_list["items"]] == [employee_session]

    _use(agent_env, "ADMIN")
    admin_list = agent_env.client.get("/api/v1/agent/sessions").json()["data"]
    assert [item["session_id"] for item in admin_list["items"]] == [admin_session]


def test_employee_cannot_confirm_foreign_pending_action(agent_env) -> None:
    _use(agent_env, "ADMIN")
    agent_env.provider.push(_tool_response("create_ticket", TICKET_ARGS))
    chat = agent_env.client.post("/api/v1/agent/chat", json={"message": "帮我创建一个 VPN 工单"})
    action_id = chat.json()["data"]["pending_action"]["action_id"]
    assert _count(agent_env, Ticket) == 0

    _use(agent_env, "EMPLOYEE")
    denied = agent_env.client.post(f"/api/v1/agent/actions/{action_id}/confirm")
    assert denied.status_code == 404
    assert _count(agent_env, Ticket) == 0

    cancelled = agent_env.client.post(f"/api/v1/agent/actions/{action_id}/cancel")
    assert cancelled.status_code == 404
    assert _count(agent_env, Ticket) == 0

    # 原所有者仍可正常确认，且只创建一张工单
    _use(agent_env, "ADMIN")
    confirmed = agent_env.client.post(f"/api/v1/agent/actions/{action_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["data"]["status"].lower() == "executed"
    assert _count(agent_env, Ticket) == 1


def test_legacy_ticket_without_owner_is_hidden_from_employees(
    client_factory, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        legacy = Ticket(
            ticket_no="TK-20250101-9999",
            title="历史遗留工单",
            description="迁移前的工单，没有归属用户。",
            requester_name="历史用户",
            requester_department="旧部门",
            category="OTHER",
            priority=TicketPriority.NORMAL,
            status=TicketStatus.NEW,
            created_by_user_id=None,
        )
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id

    employee = client_factory("EMPLOYEE")
    support = client_factory("IT_SUPPORT")

    listed = employee.get("/api/v1/tickets").json()["data"]
    assert legacy_id not in {item["id"] for item in listed}
    assert employee.get(f"/api/v1/tickets/{legacy_id}").status_code == 403
    assert support.get(f"/api/v1/tickets/{legacy_id}").status_code == 200


def test_disabled_account_token_is_rejected_immediately(
    client_factory, session_factory: sessionmaker[Session]
) -> None:
    employee = client_factory("EMPLOYEE")
    with session_factory() as db:
        user = db.query(User).filter(User.username == "employee").one()
        user.is_active = False
        db.commit()

    response = employee.get("/api/v1/tickets")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "ACCOUNT_DISABLED"


def test_role_change_revokes_old_token_immediately(
    client_factory, session_factory: sessionmaker[Session]
) -> None:
    admin = client_factory("ADMIN")
    employee = client_factory("EMPLOYEE")
    with session_factory() as db:
        user = db.query(User).filter(User.username == "employee").one()
        employee_id = user.id

    promoted = admin.patch(f"/api/v1/admin/users/{employee_id}", json={"role": "IT_SUPPORT"})
    assert promoted.status_code == 200

    response = employee.get("/api/v1/tickets")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_TOKEN"
