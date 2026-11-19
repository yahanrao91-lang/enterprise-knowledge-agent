"""ChromaDB 持久化向量库封装。

集合使用 cosine 距离；chunk_uid 作为稳定唯一 ID，重复索引使用 upsert
不会产生重复记录。所有 Chroma 异常统一转换为 VectorStoreError。
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from enterprise_knowledge_agent.knowledge.exceptions import VectorStoreError

logger = logging.getLogger(__name__)

_UPSERT_BATCH_SIZE = 100


@dataclass(frozen=True)
class VectorRecord:
    """写入向量库的最小 chunk 数据。"""

    chunk_uid: str
    chunk_index: int
    content: str
    heading: str | None
    page_number: int | None


@dataclass(frozen=True)
class VectorHit:
    """语义检索命中。distance 为 cosine distance（越小越相似）。"""

    chunk_uid: str
    distance: float
    metadata: dict[str, Any]
    content: str


class KnowledgeVectorStore:
    """按文档组织 chunk 向量的本地 Chroma 集合。"""

    def __init__(
        self,
        path: Path,
        collection_name: str = "enterprise_knowledge",
        *,
        client: Any | None = None,
    ) -> None:
        self.path = Path(path)
        self.collection_name = collection_name
        self._client = client
        self._collection: Any | None = None
        self._lock = threading.Lock()

    def _ensure_collection(self) -> Any:
        if self._collection is not None:
            return self._collection
        with self._lock:
            if self._collection is not None:
                return self._collection
            try:
                if self._client is None:
                    import chromadb
                    from chromadb.config import Settings as ChromaSettings

                    self.path.mkdir(parents=True, exist_ok=True)
                    self._client = chromadb.PersistentClient(
                        path=str(self.path),
                        settings=ChromaSettings(anonymized_telemetry=False),
                    )
                self._collection = self._client.get_or_create_collection(
                    name=self.collection_name,
                    metadata={"hnsw:space": "cosine"},
                )
            except Exception as exc:
                raise VectorStoreError(f"无法初始化向量库 {self.path}：{exc}") from exc
            logger.info("向量库已就绪 path=%s collection=%s", self.path, self.collection_name)
            return self._collection

    def upsert_document_chunks(
        self,
        *,
        document_id: int,
        document_code: str,
        document_title: str,
        filename: str,
        category: str,
        department: str,
        version: str,
        records: list[VectorRecord],
        embeddings: list[list[float]],
    ) -> int:
        """批量 upsert；返回写入的 chunk 数量。"""
        if len(records) != len(embeddings):
            raise VectorStoreError("chunk 数量与向量数量不一致")
        if not records:
            return 0
        collection = self._ensure_collection()
        ids = [record.chunk_uid for record in records]
        documents = [record.content for record in records]
        metadatas = [
            {
                "document_id": int(document_id),
                "document_code": document_code,
                "document_title": document_title,
                "filename": filename,
                "category": category,
                "department": department,
                "version": version,
                "chunk_id": int(record.chunk_index),
                "chunk_index": int(record.chunk_index),
                "heading": record.heading or "",
                "page_number": int(record.page_number) if record.page_number is not None else -1,
            }
            for record in records
        ]
        try:
            for start in range(0, len(records), _UPSERT_BATCH_SIZE):
                end = start + _UPSERT_BATCH_SIZE
                collection.upsert(
                    ids=ids[start:end],
                    embeddings=embeddings[start:end],
                    documents=documents[start:end],
                    metadatas=metadatas[start:end],
                )
        except Exception as exc:
            raise VectorStoreError(f"写入向量库失败：{exc}") from exc
        return len(records)

    def query(
        self,
        embedding: list[float],
        top_k: int,
        *,
        where: dict[str, Any] | None = None,
    ) -> list[VectorHit]:
        """按余弦距离查询 top_k。空集合返回空列表。"""
        collection = self._ensure_collection()
        try:
            if collection.count() == 0:
                return []
            result = collection.query(
                query_embeddings=[embedding],
                n_results=top_k,
                where=where or None,
                include=["metadatas", "documents", "distances"],
            )
        except Exception as exc:
            raise VectorStoreError(f"向量检索失败：{exc}") from exc
        ids = (result.get("ids") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        documents = (result.get("documents") or [[]])[0]
        hits: list[VectorHit] = []
        for chunk_uid, distance, metadata, content in zip(
            ids, distances, metadatas, documents, strict=False
        ):
            hits.append(
                VectorHit(
                    chunk_uid=str(chunk_uid),
                    distance=float(distance),
                    metadata=dict(metadata or {}),
                    content=str(content or ""),
                )
            )
        return hits

    def delete_by_document(self, document_id: int) -> None:
        collection = self._ensure_collection()
        try:
            collection.delete(where={"document_id": int(document_id)})
        except Exception as exc:
            raise VectorStoreError(f"删除文档向量失败：{exc}") from exc

    def delete_by_ids(self, chunk_uids: list[str]) -> None:
        if not chunk_uids:
            return
        collection = self._ensure_collection()
        try:
            collection.delete(ids=chunk_uids)
        except Exception as exc:
            raise VectorStoreError(f"删除向量失败：{exc}") from exc

    def list_ids_for_document(self, document_id: int) -> list[str]:
        collection = self._ensure_collection()
        try:
            result = collection.get(where={"document_id": int(document_id)}, include=[])
        except Exception as exc:
            raise VectorStoreError(f"读取文档向量失败：{exc}") from exc
        return [str(item) for item in result.get("ids") or []]

    def list_all_ids(self) -> list[str]:
        collection = self._ensure_collection()
        try:
            result = collection.get(include=[])
        except Exception as exc:
            raise VectorStoreError(f"读取向量列表失败：{exc}") from exc
        return [str(item) for item in result.get("ids") or []]

    def count(self) -> int:
        collection = self._ensure_collection()
        try:
            return int(collection.count())
        except Exception as exc:
            raise VectorStoreError(f"读取向量数量失败：{exc}") from exc
