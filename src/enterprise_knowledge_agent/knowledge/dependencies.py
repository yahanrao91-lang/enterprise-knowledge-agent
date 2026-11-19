"""知识库 FastAPI 依赖。

模型与 Chroma 客户端都是懒加载；仅构造对象不会下载模型或扫描大目录。
测试通过 dependency_overrides 注入 FakeEmbeddingProvider 与临时 Chroma。
"""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from enterprise_knowledge_agent.core.config import get_settings
from enterprise_knowledge_agent.db.session import get_db
from enterprise_knowledge_agent.knowledge.embedding import (
    EmbeddingProvider,
    SentenceTransformerEmbeddingProvider,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService
from enterprise_knowledge_agent.knowledge.vector_store import KnowledgeVectorStore


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    """返回进程级懒加载的本地 BGE provider。"""
    cfg = get_settings()
    return SentenceTransformerEmbeddingProvider(
        cfg.embedding_model_path,
        model_name=cfg.embedding_model_name,
        device=cfg.embedding_device,
        batch_size=cfg.embedding_batch_size,
        dimension=cfg.embedding_dimension,
        query_instruction=cfg.embedding_query_instruction,
    )


@lru_cache
def get_vector_store() -> KnowledgeVectorStore:
    """返回进程级 Chroma 封装；首次操作时才连接持久化目录。"""
    cfg = get_settings()
    return KnowledgeVectorStore(cfg.chroma_dir, cfg.chroma_collection)


def get_knowledge_service(
    db: Annotated[Session, Depends(get_db)],
    embedder: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    vector_store: Annotated[KnowledgeVectorStore, Depends(get_vector_store)],
) -> KnowledgeService:
    return KnowledgeService(db, embedder, vector_store)
