"""工具白名单注册表。

只允许注册表中显式声明的六个函数；不存在任何 eval/exec、动态导入、
SQL 拼接、Shell 或任意文件路径入口。
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from enterprise_knowledge_agent.agent.exceptions import ToolValidationError, UnknownToolError
from enterprise_knowledge_agent.agent.tools import knowledge_tools, ticket_tools
from enterprise_knowledge_agent.agent.tools.context import ToolContext, ToolOutcome
from enterprise_knowledge_agent.agent.tools.schemas import (
    AddTicketCommentArgs,
    CreateTicketArgs,
    GetTicketArgs,
    ListTicketsArgs,
    SearchKnowledgeArgs,
    TransitionTicketArgs,
)

MAX_TOOL_ARGUMENT_CHARS = 8000

PrepareHandler = Callable[[ToolContext, Any], ToolOutcome]
ExecuteHandler = Callable[[ToolContext, Any], dict[str, Any]]


def _reject_json_constant(value: str) -> None:
    """拒绝 NaN / Infinity 等非标准 JSON 常量。"""
    raise ValueError(f"不允许的 JSON 常量：{value}")


@dataclass(frozen=True)
class ToolSpec:
    """一个白名单工具的完整声明。"""

    name: str
    description: str
    args_model: type[BaseModel]
    is_write: bool
    prepare: PrepareHandler
    execute: ExecuteHandler | None = None

    def function_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args_model.model_json_schema(),
            },
        }


class ToolRegistry:
    """不可变工具集合，按名称精确查找。"""

    def __init__(self, specs: list[ToolSpec]) -> None:
        names = [spec.name for spec in specs]
        if len(names) != len(set(names)):
            raise ValueError("工具名称重复")
        self._specs = {spec.name: spec for spec in specs}

    def get(self, name: str) -> ToolSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise UnknownToolError(f"工具 {name} 不在白名单中")
        return spec

    def all(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def function_schemas(self) -> list[dict[str, Any]]:
        return [spec.function_schema() for spec in self._specs.values()]

    def __len__(self) -> int:
        return len(self._specs)

    @staticmethod
    def validate_arguments(spec: ToolSpec, raw_arguments: str) -> tuple[BaseModel, str]:
        """严格解析 JSON 并用 Pydantic 校验；返回参数对象与规范化 JSON。"""
        if not isinstance(raw_arguments, str):
            raise ToolValidationError("工具参数必须是 JSON 字符串")
        if len(raw_arguments) > MAX_TOOL_ARGUMENT_CHARS:
            raise ToolValidationError("工具参数超过长度上限")
        try:
            parsed = json.loads(raw_arguments, parse_constant=_reject_json_constant)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ToolValidationError("工具参数不是合法 JSON") from exc
        if not isinstance(parsed, dict):
            raise ToolValidationError("工具参数必须是 JSON 对象")
        try:
            args = spec.args_model.model_validate(parsed)
        except ValidationError as exc:
            details = [
                {
                    "field": ".".join(str(part) for part in error.get("loc", ())),
                    "type": error.get("type"),
                    "message": error.get("msg"),
                }
                for error in exc.errors()
            ]
            raise ToolValidationError("工具参数校验失败", details=details) from exc
        canonical = json.dumps(
            args.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return args, canonical


def build_default_registry() -> ToolRegistry:
    """构造固定的六个工具；调用方不能扩展或替换白名单。"""
    return ToolRegistry(
        [
            ToolSpec(
                name="search_knowledge",
                description=(
                    "检索企业 IT 知识库。回答制度、流程、VPN、账号、设备等问题前先调用。"
                    "返回真实文档片段和 citation，引用时必须使用返回的 citation。"
                ),
                args_model=SearchKnowledgeArgs,
                is_write=False,
                prepare=knowledge_tools.search_knowledge,
            ),
            ToolSpec(
                name="get_ticket",
                description="按工单编号查询工单详情、状态与最近评论。只读。",
                args_model=GetTicketArgs,
                is_write=False,
                prepare=ticket_tools.get_ticket,
            ),
            ToolSpec(
                name="list_tickets",
                description="按状态、优先级或分类查询工单列表，最多 20 条。只读。",
                args_model=ListTicketsArgs,
                is_write=False,
                prepare=ticket_tools.list_tickets,
            ),
            ToolSpec(
                name="create_ticket",
                description=(
                    "创建 IT 工单。这是写操作，必须先向用户展示预览并等待人工通过确认接口确认，"
                    "模型不能自行假定已创建。"
                ),
                args_model=CreateTicketArgs,
                is_write=True,
                prepare=ticket_tools.prepare_create_ticket,
                execute=ticket_tools.execute_create_ticket,
            ),
            ToolSpec(
                name="add_ticket_comment",
                description="给已有工单添加评论。写操作，必须等待人工确认后由服务端执行。",
                args_model=AddTicketCommentArgs,
                is_write=True,
                prepare=ticket_tools.prepare_add_comment,
                execute=ticket_tools.execute_add_comment,
            ),
            ToolSpec(
                name="transition_ticket",
                description="按工单状态机流转工单。写操作，必须等待人工确认后由服务端执行。",
                args_model=TransitionTicketArgs,
                is_write=True,
                prepare=ticket_tools.prepare_transition_ticket,
                execute=ticket_tools.execute_transition_ticket,
            ),
        ]
    )
