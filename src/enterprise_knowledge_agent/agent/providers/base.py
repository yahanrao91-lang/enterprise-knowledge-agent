"""Provider 无关的模型响应结构。

只保留业务需要的字段：文本、工具调用与结束原因。
供应商的 reasoning_content、原始响应体和请求头一律不进入业务层。
"""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class LLMToolCall:
    """模型请求的一次工具调用，arguments 保留原始 JSON 字符串。"""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class LLMResponse:
    """一次 Chat Completions 的归一化结果。

    token 与耗时为可选遥测字段，默认值保证既有 Provider/测试无需改动。
    """

    content: str | None
    tool_calls: tuple[LLMToolCall, ...] = ()
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMProvider(Protocol):
    """模型供应商协议。

    complete 必须是「无业务副作用」的请求，因此允许在供应商层做有界重试；
    工具执行（尤其是写操作）绝不在这里重试。
    """

    name: str
    model: str

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...
