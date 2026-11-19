"""认证与用户管理领域异常。"""


class AuthError(Exception):
    """认证/授权错误基类，携带稳定错误码与 HTTP 状态码。"""

    code = "AUTH_ERROR"
    http_status = 401

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        self.message = message
        self.details = details or {}
        super().__init__(message)


class AuthNotConfiguredError(AuthError):
    code = "AUTH_NOT_CONFIGURED"
    http_status = 503


class InvalidCredentialsError(AuthError):
    code = "INVALID_CREDENTIALS"
    http_status = 401


class AuthenticationRequiredError(AuthError):
    code = "AUTHENTICATION_REQUIRED"
    http_status = 401


class InvalidTokenError(AuthError):
    code = "INVALID_TOKEN"
    http_status = 401


class AccountDisabledError(AuthError):
    code = "ACCOUNT_DISABLED"
    http_status = 401


class ForbiddenError(AuthError):
    code = "FORBIDDEN"
    http_status = 403


class LoginRateLimitedError(AuthError):
    code = "LOGIN_RATE_LIMITED"
    http_status = 429

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(
            f"登录失败次数过多，请在 {retry_after_seconds} 秒后重试",
            details={"retry_after_seconds": retry_after_seconds},
        )


class UserNotFoundError(AuthError):
    code = "USER_NOT_FOUND"
    http_status = 404


class UsernameConflictError(AuthError):
    code = "USERNAME_EXISTS"
    http_status = 409


class LastAdminProtectedError(AuthError):
    code = "LAST_ADMIN_PROTECTED"
    http_status = 409


class InvalidUserOperationError(AuthError):
    code = "INVALID_USER_OPERATION"
    http_status = 400
