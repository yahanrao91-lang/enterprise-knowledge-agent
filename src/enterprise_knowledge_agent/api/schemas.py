"""统一 API 响应信封。

所有成功响应：{"success": true, "data": ..., "error": null, "meta": ...}
所有失败响应：{"success": false, "data": null, "error": {...}, "meta": ...}
错误码使用稳定的字符串，前端/Agent 可根据 code 分支处理。
"""

from typing import Any

from pydantic import BaseModel, Field

from enterprise_knowledge_agent.tickets.schemas import AuditEventRead, TicketRead


class ApiError(BaseModel):
    """错误详情。"""

    code: str = Field(description="稳定的机器可读错误码，例如 TICKET_NOT_FOUND")
    message: str = Field(description="面向调用方的错误说明")
    details: Any | None = Field(default=None, description="可选的补充信息")


class ApiResponse[T](BaseModel):
    """统一响应信封。"""

    success: bool = True
    data: T | None = None
    error: ApiError | None = None
    meta: dict[str, Any] | None = None


class TicketListMeta(BaseModel):
    """工单列表分页元信息。"""

    total: int
    limit: int
    offset: int


class TicketListResponse(ApiResponse[list[TicketRead]]):
    """工单列表响应。"""

    meta: TicketListMeta | None = None


class AuditListMeta(BaseModel):
    """审计记录列表元信息。"""

    total: int


class AuditListResponse(ApiResponse[list[AuditEventRead]]):
    """审计记录列表响应。"""

    meta: AuditListMeta | None = None
