"""统一异常处理。

领域异常 -> HTTP 状态码：
- TicketNotFoundError      -> 404 TICKET_NOT_FOUND
- InvalidTransitionError   -> 400 INVALID_TRANSITION
- DuplicateTicketNumberError -> 409 DUPLICATE_TICKET_NO
- PersistenceError         -> 500 PERSISTENCE_ERROR
- 请求校验失败             -> 422 VALIDATION_ERROR
"""

import logging
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from enterprise_knowledge_agent.agent.exceptions import AgentError, AgentToolExecutionError
from enterprise_knowledge_agent.auth.exceptions import AuthError
from enterprise_knowledge_agent.knowledge.exceptions import (
    ConsistencyError,
    DocumentEncodingError,
    DocumentNotFoundError,
    DocumentParseError,
    DocumentStateError,
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingModelUnavailableError,
    EmptyDocumentError,
    FileTooLargeError,
    KnowledgeError,
    KnowledgePersistenceError,
    ScannedPdfError,
    SearchError,
    UnsupportedFileTypeError,
    VectorStoreError,
)
from enterprise_knowledge_agent.tickets.exceptions import (
    DuplicateTicketNumberError,
    InvalidTransitionError,
    PersistenceError,
    TicketNotFoundError,
)

logger = logging.getLogger(__name__)

_HTTP_ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "UNPROCESSABLE_ENTITY",
    503: "SERVICE_UNAVAILABLE",
}


def _error_content(code: str, message: str, details: Any | None = None) -> dict[str, Any]:
    return {
        "success": False,
        "data": None,
        "error": {"code": code, "message": message, "details": details},
        "meta": None,
    }


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: Any | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(_error_content(code, message, details)),
        headers=headers,
    )


async def _ticket_not_found_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(TicketNotFoundError, exc)
    return _error_response(404, "TICKET_NOT_FOUND", str(error), {"ticket_id": error.ticket_id})


async def _invalid_transition_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(InvalidTransitionError, exc)
    return _error_response(
        400,
        "INVALID_TRANSITION",
        str(error),
        {
            "from_status": error.from_status.value,
            "to_status": error.to_status.value,
            "allowed_transitions": sorted(item.value for item in error.allowed),
        },
    )


async def _duplicate_ticket_no_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(DuplicateTicketNumberError, exc)
    return _error_response(409, "DUPLICATE_TICKET_NO", str(error), {"ticket_no": error.ticket_no})


async def _persistence_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(PersistenceError, exc)
    logger.error("数据库写入失败: %s", error)
    return _error_response(500, "PERSISTENCE_ERROR", str(error))


async def _document_not_found_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(DocumentNotFoundError, exc)
    return _error_response(
        404, "DOCUMENT_NOT_FOUND", str(error), {"document_id": error.document_id}
    )


async def _unsupported_file_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(UnsupportedFileTypeError, exc)
    return _error_response(
        415,
        "UNSUPPORTED_FILE_TYPE",
        str(error),
        {"filename": error.filename, "allowed_extensions": list(error.allowed)},
    )


async def _file_too_large_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(FileTooLargeError, exc)
    return _error_response(
        413,
        "FILE_TOO_LARGE",
        str(error),
        {"size": error.size, "max_bytes": error.max_bytes},
    )


async def _encoding_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(DocumentEncodingError, exc)
    return _error_response(
        422,
        "DOCUMENT_ENCODING_ERROR",
        str(error),
        {"filename": error.filename, "encodings": list(error.encodings)},
    )


async def _scanned_pdf_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(ScannedPdfError, exc)
    return _error_response(
        422,
        "SCANNED_PDF_NOT_SUPPORTED",
        str(error),
        {"filename": error.filename, "ocr_supported": False},
    )


async def _empty_document_handler(_request: Request, exc: Exception) -> JSONResponse:
    return _error_response(422, "EMPTY_DOCUMENT", str(cast(EmptyDocumentError, exc)))


async def _document_parse_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(DocumentParseError, exc)
    return _error_response(
        422,
        "DOCUMENT_PARSE_FAILED",
        str(error),
        {"filename": error.filename, "reason": error.reason},
    )


async def _document_state_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(DocumentStateError, exc)
    return _error_response(
        409,
        "DOCUMENT_STATE_CONFLICT",
        str(error),
        {"document_id": error.document_id, "status": error.status, "action": error.action},
    )


async def _embedding_unavailable_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(EmbeddingModelUnavailableError, exc)
    logger.error("Embedding 模型不可用: %s", error)
    return _error_response(503, "EMBEDDING_MODEL_UNAVAILABLE", str(error))


async def _embedding_dimension_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(EmbeddingDimensionError, exc)
    logger.error("Embedding 维度不匹配: %s", error)
    return _error_response(
        500,
        "EMBEDDING_DIMENSION_MISMATCH",
        str(error),
        {"expected": error.expected, "actual": error.actual},
    )


async def _embedding_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(EmbeddingError, exc)
    logger.error("Embedding 计算失败: %s", error)
    return _error_response(503, "EMBEDDING_ERROR", str(error))


async def _vector_store_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(VectorStoreError, exc)
    logger.error("向量库不可用: %s", error)
    return _error_response(503, "VECTOR_STORE_UNAVAILABLE", str(error))


async def _search_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(SearchError, exc)
    logger.error("知识检索失败: %s", error)
    return _error_response(500, "SEARCH_FAILED", str(error))


async def _consistency_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(ConsistencyError, exc)
    logger.error("跨存储一致性错误: %s", error)
    return _error_response(500, "KNOWLEDGE_INCONSISTENCY", str(error))


async def _knowledge_persistence_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(KnowledgePersistenceError, exc)
    logger.error("知识库写入失败: %s", error)
    return _error_response(500, "KNOWLEDGE_PERSISTENCE_ERROR", str(error))


async def _knowledge_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(KnowledgeError, exc)
    logger.error("知识库操作失败: %s", error)
    return _error_response(500, "KNOWLEDGE_ERROR", str(error))


async def _auth_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(AuthError, exc)
    headers = None
    if error.http_status in {401, 403}:
        headers = {"WWW-Authenticate": "Bearer"}
    if error.http_status == 429:
        retry_after = getattr(error, "retry_after_seconds", None)
        if retry_after is not None:
            headers = {"Retry-After": str(retry_after)}
    return _error_response(error.http_status, error.code, str(error), error.details, headers)


async def _agent_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(AgentError, exc)
    details = error.details
    if isinstance(error, AgentToolExecutionError):
        details = {
            **(details or {}),
            "tool_name": error.tool_name,
            "execution_error_code": error.error_code,
        }
    return _error_response(error.http_status, error.code, str(error), details)


async def _validation_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(RequestValidationError, exc)
    details = [
        {key: value for key, value in item.items() if key not in {"ctx", "url"}}
        for item in error.errors()
    ]
    return _error_response(422, "VALIDATION_ERROR", "请求参数校验失败", details)


async def _http_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(StarletteHTTPException, exc)
    code = _HTTP_ERROR_CODES.get(error.status_code, "HTTP_ERROR")
    message = error.detail if isinstance(error.detail, str) else "HTTP 请求失败"
    return _error_response(error.status_code, code, message)


async def _unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("未处理异常", exc_info=exc)
    return _error_response(500, "INTERNAL_SERVER_ERROR", "服务器内部错误")


def register_exception_handlers(app: FastAPI) -> None:
    """把领域异常与通用 HTTP 异常统一转换为 JSON 错误信封。"""
    app.add_exception_handler(TicketNotFoundError, _ticket_not_found_handler)
    app.add_exception_handler(InvalidTransitionError, _invalid_transition_handler)
    app.add_exception_handler(DuplicateTicketNumberError, _duplicate_ticket_no_handler)
    app.add_exception_handler(PersistenceError, _persistence_handler)
    app.add_exception_handler(DocumentNotFoundError, _document_not_found_handler)
    app.add_exception_handler(UnsupportedFileTypeError, _unsupported_file_handler)
    app.add_exception_handler(FileTooLargeError, _file_too_large_handler)
    app.add_exception_handler(DocumentEncodingError, _encoding_handler)
    app.add_exception_handler(ScannedPdfError, _scanned_pdf_handler)
    app.add_exception_handler(EmptyDocumentError, _empty_document_handler)
    app.add_exception_handler(DocumentParseError, _document_parse_handler)
    app.add_exception_handler(DocumentStateError, _document_state_handler)
    app.add_exception_handler(EmbeddingModelUnavailableError, _embedding_unavailable_handler)
    app.add_exception_handler(EmbeddingDimensionError, _embedding_dimension_handler)
    app.add_exception_handler(EmbeddingError, _embedding_handler)
    app.add_exception_handler(VectorStoreError, _vector_store_handler)
    app.add_exception_handler(SearchError, _search_handler)
    app.add_exception_handler(ConsistencyError, _consistency_handler)
    app.add_exception_handler(KnowledgePersistenceError, _knowledge_persistence_handler)
    app.add_exception_handler(KnowledgeError, _knowledge_handler)
    app.add_exception_handler(AuthError, _auth_error_handler)
    app.add_exception_handler(AgentError, _agent_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)
