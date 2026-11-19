"""健康检查接口。"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.api.schemas import ApiResponse
from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.core.time import utcnow
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.tickets.schemas import HealthData

logger = logging.getLogger(__name__)

router = APIRouter(tags=["系统"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get(
    "/health",
    response_model=ApiResponse[HealthData],
    summary="健康检查",
    description="检查服务进程与数据库连接是否正常。数据库不可用时返回 503。",
    responses={503: {"description": "数据库不可用"}},
)
def health_check(db: DbSession) -> ApiResponse[HealthData]:
    settings = get_settings()
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.exception("健康检查失败：数据库不可用")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="数据库不可用",
        ) from exc

    return ApiResponse(
        data=HealthData(
            status="ok",
            version=settings.app_version,
            environment=settings.environment,
            database="ok",
            timestamp=utcnow(),
        )
    )
