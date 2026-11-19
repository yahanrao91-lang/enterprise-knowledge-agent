"""Agent 领域异常。

异常只携带稳定错误码、HTTP 状态和可公开展示的说明；
不携带 API Key、请求头、完整堆栈或供应商原始响应体。
"""

from typing import Any


class AgentError(Exception):
    """Agent 异常基类。"""

    code = "AGENT_ERROR"
    http_status = 500

    def __init__(self, message: str, *, details: Any | None = None) -> None:
        self.details = details
        super().__init__(message)


class AgentDisabledError(AgentError):
    code = "AGENT_DISABLED"
    http_status = 503


class AgentNotConfiguredError(AgentError):
    code = "AGENT_NOT_CONFIGURED"
    http_status = 503


class AgentProviderError(AgentError):
    code = "AGENT_PROVIDER_ERROR"
    http_status = 502


class AgentTimeoutError(AgentError):
    code = "AGENT_TIMEOUT"
    http_status = 504


class AgentRateLimitError(AgentError):
    code = "AGENT_RATE_LIMITED"
    http_status = 503


class AgentAuthenticationError(AgentError):
    code = "AGENT_AUTH_FAILED"
    http_status = 503


class AgentInsufficientBalanceError(AgentError):
    code = "AGENT_INSUFFICIENT_BALANCE"
    http_status = 503


class AgentContextTooLongError(AgentError):
    code = "AGENT_CONTEXT_TOO_LONG"
    http_status = 400


class AgentEmptyResponseError(AgentError):
    code = "AGENT_EMPTY_RESPONSE"
    http_status = 502


class AgentPersistenceError(AgentError):
    code = "AGENT_PERSISTENCE_ERROR"
    http_status = 500


class AgentSessionNotFoundError(AgentError):
    code = "AGENT_SESSION_NOT_FOUND"
    http_status = 404


class PendingActionNotFoundError(AgentError):
    code = "PENDING_ACTION_NOT_FOUND"
    http_status = 404


class PendingActionExpiredError(AgentError):
    code = "PENDING_ACTION_EXPIRED"
    http_status = 409


class PendingActionStateError(AgentError):
    code = "PENDING_ACTION_STATE_CONFLICT"
    http_status = 409


class PendingActionHashMismatchError(AgentError):
    code = "PENDING_ACTION_HASH_MISMATCH"
    http_status = 409


class ToolValidationError(AgentError):
    code = "INVALID_TOOL_ARGUMENTS"
    http_status = 422


class UnknownToolError(AgentError):
    code = "UNKNOWN_TOOL"
    http_status = 400


class AgentToolExecutionError(AgentError):
    """工具已执行但业务失败；不会再自动重试。"""

    code = "AGENT_TOOL_EXECUTION_FAILED"
    http_status = 409

    def __init__(
        self,
        message: str,
        *,
        tool_name: str,
        error_code: str,
        details: Any | None = None,
    ) -> None:
        self.tool_name = tool_name
        self.error_code = error_code
        super().__init__(message, details=details)
