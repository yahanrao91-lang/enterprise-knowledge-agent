"""统一审计事件写入。

审计事件与业务操作在同一事务中追加；调用方决定何时提交。
不记录密码、Token、Authorization Header 或模型内部推理。
"""

from typing import Any

from sqlalchemy.orm import Session

from enterprise_knowledge_agent.models.audit_event import AuditEvent
from enterprise_knowledge_agent.models.enums import ActorType, AuditAction


def record_event(
    db: Session,
    *,
    action: AuditAction,
    actor_type: ActorType,
    actor_name: str,
    actor_user_id: int | None = None,
    ticket_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        action=action,
        actor_type=actor_type,
        actor_name=actor_name[:100],
        actor_user_id=actor_user_id,
        ticket_id=ticket_id,
        details_json=details or {},
    )
    db.add(event)
    return event
