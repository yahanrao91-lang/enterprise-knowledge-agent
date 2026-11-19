"""演示数据生成。

幂等策略：
- 每条演示工单使用固定编号 DEMO-0001 ~ DEMO-0008；
- 已存在的编号直接跳过，不重复创建评论或状态变更；
- `--reset` 只删除编号以 DEMO- 开头的演示工单，不影响真实业务数据。

所有姓名、部门、内容均为虚构演示信息。
"""

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.db.session import transaction
from enterprise_knowledge_agent.models.audit_event import AuditEvent
from enterprise_knowledge_agent.models.enums import ActorType, TicketStatus
from enterprise_knowledge_agent.models.ticket import Ticket
from enterprise_knowledge_agent.tickets import service
from enterprise_knowledge_agent.tickets.schemas import CommentCreate, TicketCreate

logger = logging.getLogger(__name__)

DEMO_TICKET_PREFIX = "DEMO-"
DEMO_ACTOR_NAME = "IT 支持-演示工程师"


@dataclass(frozen=True)
class SeedResult:
    """演示数据初始化结果。"""

    created: int
    skipped: int
    total: int


# 每条工单包含基础信息与按时间顺序执行的 timeline
DEMO_TICKETS: list[dict[str, Any]] = [
    {
        "ticket_no": "DEMO-0001",
        "data": {
            "title": "公司 VPN 连不上",
            "description": "已重启电脑和路由器，VPN 客户端仍提示连接超时，无法访问内网系统。",
            "requester_name": "演示员工-张明",
            "requester_department": "财务部",
            "category": "VPN",
            "priority": "HIGH",
        },
        "timeline": [
            {
                "type": "comment",
                "author_type": ActorType.USER,
                "author_name": "演示员工-张明",
                "content": "补充：错误码为 619，家中网络正常。",
            }
        ],
    },
    {
        "ticket_no": "DEMO-0002",
        "data": {
            "title": "公司 Wi-Fi 无法连接",
            "description": "在 12 楼会议室附近搜索不到公司 Wi-Fi，其他同事可以正常连接。",
            "requester_name": "演示员工-李华",
            "requester_department": "市场部",
            "category": "WIFI",
            "priority": "NORMAL",
        },
        "timeline": [
            {
                "type": "transition",
                "target": TicketStatus.IN_PROGRESS,
                "note": "已受理，远程检查无线接入点",
            },
            {
                "type": "comment",
                "author_type": ActorType.AGENT,
                "author_name": DEMO_ACTOR_NAME,
                "content": "已定位到 12 楼 AP 离线，正在联系网络组恢复。",
            },
        ],
    },
    {
        "ticket_no": "DEMO-0003",
        "data": {
            "title": "企业邮箱无法登录",
            "description": "输入正确密码后邮箱网页端提示账号被锁定，影响对外邮件收发。",
            "requester_name": "演示员工-王芳",
            "requester_department": "人力资源部",
            "category": "EMAIL",
            "priority": "URGENT",
        },
        "timeline": [
            {
                "type": "transition",
                "target": TicketStatus.IN_PROGRESS,
                "note": "紧急工单，立即处理",
            },
            {
                "type": "comment",
                "author_type": ActorType.AGENT,
                "author_name": DEMO_ACTOR_NAME,
                "content": "账号因多次输错密码被锁定，请确认是否本人操作以便解锁。",
            },
            {
                "type": "transition",
                "target": TicketStatus.WAITING_USER,
                "note": "等待用户确认身份",
            },
        ],
    },
    {
        "ticket_no": "DEMO-0004",
        "data": {
            "title": "软件安装申请：Microsoft Visio",
            "description": "需要安装 Visio 用于绘制流程图，已获得部门负责人审批。",
            "requester_name": "演示员工-赵强",
            "requester_department": "研发部",
            "category": "SOFTWARE",
            "priority": "LOW",
        },
        "timeline": [
            {
                "type": "transition",
                "target": TicketStatus.IN_PROGRESS,
                "note": "核对软件授权",
            },
            {
                "type": "comment",
                "author_type": ActorType.AGENT,
                "author_name": DEMO_ACTOR_NAME,
                "content": "授权已确认，已通过软件中心推送安装包。",
            },
            {
                "type": "transition",
                "target": TicketStatus.RESOLVED,
                "note": "软件安装完成，用户确认可用",
            },
        ],
    },
    {
        "ticket_no": "DEMO-0005",
        "data": {
            "title": "打印机卡纸后无法打印",
            "description": "三楼公共打印机卡纸处理完后仍显示错误，所有同事都无法打印。",
            "requester_name": "演示员工-陈静",
            "requester_department": "行政部",
            "category": "PRINTER",
            "priority": "NORMAL",
        },
        "timeline": [
            {
                "type": "transition",
                "target": TicketStatus.IN_PROGRESS,
                "note": "现场检查打印机",
            },
            {
                "type": "comment",
                "author_type": ActorType.AGENT,
                "author_name": DEMO_ACTOR_NAME,
                "content": "清理残留纸屑并重启打印服务，测试打印正常。",
            },
            {
                "type": "transition",
                "target": TicketStatus.RESOLVED,
                "note": "故障已排除",
            },
            {
                "type": "transition",
                "target": TicketStatus.CLOSED,
                "note": "用户三天内无异常反馈，关闭工单",
            },
        ],
    },
    {
        "ticket_no": "DEMO-0006",
        "data": {
            "title": "笔记本电池续航异常",
            "description": "办公笔记本电池续航从 6 小时下降到 1 小时，怀疑电池老化。",
            "requester_name": "演示员工-刘洋",
            "requester_department": "销售部",
            "category": "HARDWARE",
            "priority": "NORMAL",
        },
        "timeline": [
            {
                "type": "transition",
                "target": TicketStatus.CANCELLED,
                "note": "用户已自行申请更换新设备，取消本次工单",
            }
        ],
    },
    {
        "ticket_no": "DEMO-0007",
        "data": {
            "title": "VPN 访问权限申请",
            "description": "新入职员工申请 VPN 账号，用于远程访问内部知识库。",
            "requester_name": "演示员工-孙悦",
            "requester_department": "战略部",
            "category": "ACCESS",
            "priority": "LOW",
        },
        "timeline": [],
    },
    {
        "ticket_no": "DEMO-0008",
        "data": {
            "title": "会议室投影仪无信号",
            "description": "5 楼大会议室投影仪连接笔记本后显示无信号，影响下午客户演示。",
            "requester_name": "演示员工-周凯",
            "requester_department": "市场部",
            "category": "HARDWARE",
            "priority": "HIGH",
        },
        "timeline": [
            {
                "type": "transition",
                "target": TicketStatus.IN_PROGRESS,
                "note": "优先处理，现场排查",
            },
            {
                "type": "comment",
                "author_type": ActorType.AGENT,
                "author_name": DEMO_ACTOR_NAME,
                "content": "已更换 HDMI 线并切换信号源，正在等待用户确认。",
            },
        ],
    },
]


def _find_demo_ticket(db: Session, ticket_no: str) -> Ticket | None:
    return db.scalar(select(Ticket).where(Ticket.ticket_no == ticket_no))


def _apply_timeline(db: Session, ticket: Ticket, timeline: list[dict[str, Any]]) -> None:
    """按定义顺序应用状态流转与评论。"""
    for step in timeline:
        if step["type"] == "transition":
            service.transition_ticket(
                db,
                ticket.id,
                target_status=TicketStatus(step["target"]),
                actor_type=ActorType.AGENT,
                actor_name=step.get("actor_name", DEMO_ACTOR_NAME),
                note=step.get("note"),
            )
        elif step["type"] == "comment":
            service.add_comment(
                db,
                ticket.id,
                CommentCreate(content=step["content"]),
                author_type=ActorType(step["author_type"]),
                author_name=step["author_name"],
            )
        else:  # pragma: no cover - 防御性分支，演示数据定义错误时快速失败
            raise ValueError(f"未知的 timeline 步骤类型: {step['type']}")


def reset_demo_data(db: Session) -> int:
    """删除全部演示工单及其审计记录，返回删除数量。"""
    ticket_ids = list(
        db.scalars(select(Ticket.id).where(Ticket.ticket_no.like(f"{DEMO_TICKET_PREFIX}%")))
    )
    if not ticket_ids:
        return 0

    with transaction(db):
        # 审计记录先删除；评论由 tickets 表 ON DELETE CASCADE 清理
        db.execute(delete(AuditEvent).where(AuditEvent.ticket_id.in_(ticket_ids)))
        db.execute(delete(Ticket).where(Ticket.id.in_(ticket_ids)))

    logger.info("已删除 %d 条演示工单", len(ticket_ids))
    return len(ticket_ids)


def _count_demo_tickets(db: Session) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Ticket)
            .where(Ticket.ticket_no.like(f"{DEMO_TICKET_PREFIX}%"))
        )
        or 0
    )


def seed_demo_data(db: Session, *, reset: bool = False) -> SeedResult:
    """初始化演示工单。重复执行安全，不会产生重复数据。"""
    if reset:
        reset_demo_data(db)

    created = 0
    skipped = 0

    for spec in DEMO_TICKETS:
        if _find_demo_ticket(db, spec["ticket_no"]) is not None:
            skipped += 1
            continue

        data = spec["data"]
        payload = TicketCreate(
            title=data["title"],
            description=data["description"],
            category=data.get("category", "OTHER"),
            priority=data.get("priority", "NORMAL"),
        )
        ticket = service.create_ticket(
            db,
            payload,
            requester_name=data["requester_name"],
            requester_department=data["requester_department"],
            ticket_no=spec["ticket_no"],
            actor_name=data["requester_name"],
        )
        _apply_timeline(db, ticket, spec["timeline"])
        created += 1

    total = _count_demo_tickets(db)
    logger.info("演示数据初始化完成 created=%d skipped=%d total=%d", created, skipped, total)
    return SeedResult(created=created, skipped=skipped, total=total)
