"""DeepSeek Provider 归一化、重试与错误映射测试（不访问真实网络）。"""

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from openai import (
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    RateLimitError,
)

from enterprise_knowledge_agent.agent.exceptions import (
    AgentAuthenticationError,
    AgentContextTooLongError,
    AgentEmptyResponseError,
    AgentInsufficientBalanceError,
    AgentNotConfiguredError,
    AgentProviderError,
    AgentRateLimitError,
    AgentTimeoutError,
)
from enterprise_knowledge_agent.agent.providers.deepseek import DeepSeekProvider

REQUEST = httpx.Request("POST", "https://api.deepseek.com/chat/completions")


def _response(status: int) -> httpx.Response:
    return httpx.Response(status, request=REQUEST)


class FakeCompletions:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _client(outcomes: list[Any]) -> tuple[Any, FakeCompletions]:
    completions = FakeCompletions(outcomes)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return client, completions


def _text_response(text: str) -> Any:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=text, tool_calls=None, reasoning_content="secret"),
                finish_reason="stop",
            )
        ]
    )


def _provider(
    outcomes: list[Any], *, max_retries: int = 0, sleeps: list[float] | None = None
) -> tuple[DeepSeekProvider, FakeCompletions]:
    client, completions = _client(outcomes)
    recorded = sleeps if sleeps is not None else []

    def _sleep(seconds: float) -> None:
        recorded.append(seconds)

    provider = DeepSeekProvider(
        api_key="test-key",
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        max_retries=max_retries,
        client=client,
        sleep=_sleep,
    )
    return provider, completions


def test_provider_requires_api_key() -> None:
    with pytest.raises(AgentNotConfiguredError):
        DeepSeekProvider(api_key="", base_url="https://api.deepseek.com", model="deepseek-flash")


def test_provider_returns_text_and_disables_thinking() -> None:
    provider, completions = _provider([_text_response("你好")])

    result = provider.complete([{"role": "user", "content": "hi"}])

    assert result.content == "你好"
    assert result.tool_calls == ()
    call = completions.calls[0]
    assert call["model"] == "deepseek-flash"
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "tools" not in call
    assert call["stream"] is False


def test_provider_records_usage_and_latency() -> None:
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="收到", tool_calls=None),
                finish_reason="stop",
            )
        ],
        usage=SimpleNamespace(prompt_tokens=123, completion_tokens=45),
    )
    provider, _ = _provider([response])

    result = provider.complete([{"role": "user", "content": "hi"}])

    assert result.prompt_tokens == 123
    assert result.completion_tokens == 45
    assert result.total_tokens == 168
    assert result.latency_ms >= 0.0


def test_provider_defaults_usage_when_response_has_no_usage() -> None:
    provider, _ = _provider([_text_response("没有 usage")])

    result = provider.complete([{"role": "user", "content": "hi"}])

    assert result.prompt_tokens == 0
    assert result.completion_tokens == 0
    assert result.total_tokens == 0
    assert result.latency_ms >= 0.0


def test_provider_parses_tool_calls_and_ignores_reasoning() -> None:
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=None,
                    reasoning_content="绝不能持久化的推理",
                    tool_calls=[
                        SimpleNamespace(
                            id="call_1",
                            function=SimpleNamespace(
                                name="search_knowledge",
                                arguments='{"query":"VPN 连不上","top_k":3}',
                            ),
                        )
                    ],
                ),
                finish_reason="tool_calls",
            )
        ]
    )
    provider, completions = _provider([response])

    result = provider.complete(
        [{"role": "user", "content": "查一下 VPN"}],
        tools=[{"type": "function", "function": {"name": "search_knowledge"}}],
    )

    assert result.tool_calls[0].id == "call_1"
    assert result.tool_calls[0].name == "search_knowledge"
    assert result.tool_calls[0].arguments.startswith("{")
    assert completions.calls[0]["tool_choice"] == "auto"
    assert "reasoning" not in str(result)


def test_provider_retries_timeout_then_raises() -> None:
    sleeps: list[float] = []
    provider, completions = _provider(
        [APITimeoutError(request=REQUEST), APITimeoutError(request=REQUEST)],
        max_retries=1,
        sleeps=sleeps,
    )

    with pytest.raises(AgentTimeoutError):
        provider.complete([{"role": "user", "content": "hi"}])

    assert len(completions.calls) == 2
    assert len(sleeps) == 1


def test_provider_retries_server_error_then_succeeds() -> None:
    provider, completions = _provider(
        [
            APIStatusError("server error", response=_response(500), body=None),
            _text_response("恢复"),
        ],
        max_retries=1,
    )

    result = provider.complete([{"role": "user", "content": "hi"}])

    assert result.content == "恢复"
    assert len(completions.calls) == 2


def test_provider_maps_authentication_error() -> None:
    provider, _ = _provider([AuthenticationError("bad key", response=_response(401), body=None)])

    with pytest.raises(AgentAuthenticationError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_maps_insufficient_balance() -> None:
    provider, _ = _provider([APIStatusError("no balance", response=_response(402), body=None)])

    with pytest.raises(AgentInsufficientBalanceError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_maps_context_too_long() -> None:
    provider, _ = _provider(
        [
            BadRequestError(
                "maximum context length exceeded",
                response=_response(400),
                body=None,
            )
        ]
    )

    with pytest.raises(AgentContextTooLongError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_maps_generic_bad_request() -> None:
    provider, _ = _provider([BadRequestError("bad parameter", response=_response(400), body=None)])

    with pytest.raises(AgentProviderError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_maps_rate_limit() -> None:
    provider, _ = _provider([RateLimitError("slow down", response=_response(429), body=None)])

    with pytest.raises(AgentRateLimitError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_empty_response_is_rejected() -> None:
    provider, _ = _provider([SimpleNamespace(choices=[])])

    with pytest.raises(AgentEmptyResponseError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_empty_message_is_rejected() -> None:
    provider, _ = _provider(
        [SimpleNamespace(choices=[SimpleNamespace(message=None, finish_reason=None)])]
    )

    with pytest.raises(AgentEmptyResponseError):
        provider.complete([{"role": "user", "content": "hi"}])


def test_provider_dependency_reports_disabled(monkeypatch) -> None:
    from types import SimpleNamespace

    import enterprise_knowledge_agent.agent.dependencies as dependencies
    from enterprise_knowledge_agent.agent.exceptions import AgentDisabledError

    monkeypatch.setattr(
        dependencies,
        "get_settings",
        lambda: SimpleNamespace(agent_enabled=False),
    )
    dependencies.get_llm_provider.cache_clear()
    try:
        with pytest.raises(AgentDisabledError):
            dependencies.get_llm_provider()
    finally:
        dependencies.get_llm_provider.cache_clear()


def test_provider_dependency_reports_missing_key(monkeypatch) -> None:
    from types import SimpleNamespace

    import enterprise_knowledge_agent.agent.dependencies as dependencies
    from enterprise_knowledge_agent.agent.exceptions import AgentNotConfiguredError

    monkeypatch.setattr(
        dependencies,
        "get_settings",
        lambda: SimpleNamespace(agent_enabled=True, agent_provider_configured=False),
    )
    dependencies.get_llm_provider.cache_clear()
    try:
        with pytest.raises(AgentNotConfiguredError):
            dependencies.get_llm_provider()
    finally:
        dependencies.get_llm_provider.cache_clear()
