"""DeepSeek 官方 OpenAI 兼容接口实现。

- base_url: https://api.deepseek.com
- model: deepseek-flash
- 仅通过 Chat Completions + Function Calling
- 默认关闭 thinking：extra_body={"thinking": {"type": "disabled"}}
- 只对有副作用的工具调用「不重试」；模型 API 请求可在有界次数内重试
"""

import logging
import time
from collections.abc import Callable
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    OpenAIError,
    PermissionDeniedError,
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
from enterprise_knowledge_agent.agent.providers.base import LLMResponse, LLMToolCall

logger = logging.getLogger(__name__)

DEFAULT_MAX_RETRIES = 2
_RETRY_BASE_DELAY_SECONDS = 0.4
_RETRY_MAX_DELAY_SECONDS = 2.0
_CONTEXT_KEYWORDS = ("context length", "context_length", "maximum context", "too many tokens")


class DeepSeekProvider:
    """DeepSeek Chat Completions Provider。"""

    name = "deepseek"

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str,
        model: str,
        timeout_seconds: float = 45.0,
        max_retries: int = DEFAULT_MAX_RETRIES,
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise AgentNotConfiguredError(
                "未配置 DEEPSEEK_API_KEY，无法调用模型；请在本机 .env 中配置后重启服务"
            )
        self.model = model
        self._max_retries = max(0, max_retries)
        self._sleep = sleep
        self._client = client or OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=0,
        )

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "stream": False,
            "extra_body": {"thinking": {"type": "disabled"}},
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        last_error: Exception | None = None
        started_at = time.perf_counter()
        for attempt in range(self._max_retries + 1):
            try:
                response = self._client.chat.completions.create(**kwargs)
                latency_ms = (time.perf_counter() - started_at) * 1000.0
                return self._to_llm_response(response, latency_ms=latency_ms)
            except APITimeoutError as exc:
                last_error = AgentTimeoutError("模型请求超时，请稍后重试")
                if attempt < self._max_retries:
                    self._backoff(attempt)
                    continue
                raise last_error from exc
            except APIConnectionError as exc:
                last_error = AgentProviderError("无法连接模型服务，请检查网络或稍后重试")
                if attempt < self._max_retries:
                    self._backoff(attempt)
                    continue
                raise last_error from exc
            except RateLimitError as exc:
                last_error = AgentRateLimitError("模型服务限流，请稍后重试")
                if attempt < self._max_retries:
                    self._backoff(attempt)
                    continue
                raise last_error from exc
            except AuthenticationError as exc:
                raise AgentAuthenticationError("模型服务认证失败，请检查本机 API Key 配置") from exc
            except PermissionDeniedError as exc:
                raise AgentAuthenticationError("模型服务拒绝访问，请检查 API Key 权限") from exc
            except BadRequestError as exc:
                raise self._map_bad_request(exc) from exc
            except APIStatusError as exc:
                if exc.status_code >= 500 and attempt < self._max_retries:
                    last_error = AgentProviderError("模型服务暂时不可用，请稍后重试")
                    self._backoff(attempt)
                    continue
                raise self._map_status_error(exc) from exc
            except OpenAIError as exc:
                logger.warning("DeepSeek 调用失败 type=%s", type(exc).__name__)
                raise AgentProviderError("模型服务调用失败，请稍后重试") from exc

        if isinstance(last_error, AgentProviderError):
            raise last_error
        raise AgentProviderError("模型服务调用失败，请稍后重试")

    def _backoff(self, attempt: int) -> None:
        delay = min(_RETRY_BASE_DELAY_SECONDS * (2**attempt), _RETRY_MAX_DELAY_SECONDS)
        self._sleep(delay)

    def _map_status_error(self, exc: APIStatusError) -> Exception:
        status = exc.status_code
        if status == 401:
            return AgentAuthenticationError("模型服务认证失败，请检查本机 API Key 配置")
        if status == 402:
            return AgentInsufficientBalanceError("模型账户余额不足，请充值后重试")
        if status == 429:
            return AgentRateLimitError("模型服务限流，请稍后重试")
        if status in (400, 413) and self._looks_like_context_error(str(exc)):
            return AgentContextTooLongError("对话上下文过长，请新开会话或缩短问题")
        if status == 400:
            return AgentProviderError("模型服务拒绝了请求（HTTP 400）")
        if status >= 500:
            return AgentProviderError("模型服务暂时不可用，请稍后重试")
        return AgentProviderError(f"模型服务返回异常状态（HTTP {status}）")

    def _map_bad_request(self, exc: BadRequestError) -> Exception:
        if self._looks_like_context_error(str(exc)):
            return AgentContextTooLongError("对话上下文过长，请新开会话或缩短问题")
        return AgentProviderError("模型服务拒绝了请求（HTTP 400）")

    @staticmethod
    def _looks_like_context_error(message: str) -> bool:
        lowered = message.lower()
        return any(keyword in lowered for keyword in _CONTEXT_KEYWORDS)

    @staticmethod
    def _to_llm_response(response: Any, *, latency_ms: float = 0.0) -> LLMResponse:
        choices = getattr(response, "choices", None) or []
        if not choices:
            raise AgentEmptyResponseError("模型返回了空响应")
        choice = choices[0]
        message = getattr(choice, "message", None)
        if message is None:
            raise AgentEmptyResponseError("模型返回了空消息")

        content = getattr(message, "content", None)
        raw_tool_calls = getattr(message, "tool_calls", None) or []
        tool_calls: list[LLMToolCall] = []
        for index, item in enumerate(raw_tool_calls):
            function = getattr(item, "function", None)
            name = getattr(function, "name", None) if function is not None else None
            if not name:
                continue
            arguments = getattr(function, "arguments", None) or "{}"
            tool_calls.append(
                LLMToolCall(
                    id=getattr(item, "id", None) or f"call_{index}",
                    name=str(name),
                    arguments=str(arguments),
                )
            )

        if not content and not tool_calls:
            raise AgentEmptyResponseError("模型返回了空响应")

        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        return LLMResponse(
            content=content,
            tool_calls=tuple(tool_calls),
            finish_reason=getattr(choice, "finish_reason", None),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
        )
