"""离线测试用 Mock Provider。

按脚本依次返回 LLMResponse；脚本项也可以是异常实例，用于验证错误归一化。
普通 pytest 永远不访问真实 DeepSeek API。
"""

import copy
from collections.abc import Iterable
from typing import Any

from enterprise_knowledge_agent.agent.exceptions import AgentProviderError
from enterprise_knowledge_agent.agent.providers.base import LLMResponse


class MockLLMProvider:
    """可编排响应、记录调用的测试 Provider。"""

    name = "mock"
    model = "mock-model"

    def __init__(self, responses: Iterable[LLMResponse | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def push(self, response: LLMResponse | Exception) -> None:
        """追加脚本响应，便于测试先构造客户端再编排多轮行为。"""
        self._responses.append(response)

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        if not self._responses:
            raise AgentProviderError("Mock Provider 没有更多脚本化响应")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
