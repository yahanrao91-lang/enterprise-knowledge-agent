"""工单 API 的请求 / 响应 Schema。"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from enterprise_knowledge_agent.models.enums import (
    ActorType,
    AuditAction,
    TicketPriority,
    TicketStatus,
)


class TicketCreate(BaseModel):
    """创建工单请求。

    请求人姓名与部门由后端从当前登录用户资料注入，客户端不能自行指定。
    """

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
        json_schema_extra={
            "example": {
                "title": "公司 VPN 连不上",
                "description": "已重启电脑和路由器，VPN 客户端仍提示连接超时。",
                "category": "VPN",
                "priority": "HIGH",
            }
        },
    )

    title: str = Field(min_length=1, max_length=200, description="问题标题")
    description: str = Field(min_length=1, max_length=5000, description="问题详细描述")
    category: str = Field(
        default="OTHER",
        min_length=1,
        max_length=50,
        description="问题分类，例如 VPN / WIFI / EMAIL / SOFTWARE / PRINTER",
    )
    priority: TicketPriority = Field(
        default=TicketPriority.NORMAL, description="优先级：LOW / NORMAL / HIGH / URGENT"
    )


class TicketRead(BaseModel):
    """工单基础信息。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_no: str
    title: str
    description: str
    requester_name: str
    requester_department: str
    category: str
    priority: TicketPriority
    status: TicketStatus
    assigned_to: str | None
    created_by_user_id: int | None = None
    created_at: datetime
    updated_at: datetime


class CommentRead(BaseModel):
    """工单评论。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    author_type: ActorType
    author_name: str
    content: str
    created_at: datetime


class TicketDetail(TicketRead):
    """工单详情（附带评论列表）。"""

    comments: list[CommentRead] = Field(default_factory=list)


class CommentCreate(BaseModel):
    """添加评论请求。评论人身份由后端从当前登录用户注入。"""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
        json_schema_extra={
            "example": {
                "content": "已收到，请提供 VPN 客户端错误截图。",
            }
        },
    )

    content: str = Field(min_length=1, max_length=2000, description="评论内容")


class TransitionRequest(BaseModel):
    """修改工单状态请求。操作人身份由后端从当前登录用户注入。"""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
        json_schema_extra={
            "example": {
                "target_status": "IN_PROGRESS",
                "note": "已开始处理",
            }
        },
    )

    target_status: TicketStatus = Field(description="目标状态")
    note: str | None = Field(default=None, max_length=500, description="变更说明（写入审计日志）")


class AuditEventRead(BaseModel):
    """审计事件。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int | None
    action: AuditAction
    actor_type: ActorType
    actor_name: str
    actor_user_id: int | None = None
    details_json: dict[str, Any]
    created_at: datetime


class HealthData(BaseModel):
    """健康检查数据。"""

    status: str
    version: str
    environment: str
    database: str
    timestamp: datetime
