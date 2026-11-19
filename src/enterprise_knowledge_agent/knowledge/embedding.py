"""Embedding 提供者抽象与本地 BGE 实现。

生产/演示只使用本地 sentence-transformers 模型；模型缺失时显式失败，
绝不静默切换到假实现。确定性 Fake provider 仅存在于 tests/fakes.py。
"""

import logging
import threading
from pathlib import Path
from typing import Protocol

import numpy as np

from enterprise_knowledge_agent.knowledge.exceptions import (
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingModelUnavailableError,
    EmbeddingValueError,
)

logger = logging.getLogger(__name__)

BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："

_REQUIRED_MODEL_FILES = (
    "config.json",
    "modules.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
)


class EmbeddingProvider(Protocol):
    """Embedding 提供者协议。所有实现必须返回归一化向量。"""

    model_name: str
    dimension: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]: ...


def _validate_matrix(vectors: np.ndarray, expected_dimension: int) -> np.ndarray:
    """校验有限值、维度和零向量，并返回按行 L2 归一化的数组。"""
    if vectors.ndim != 2:
        raise EmbeddingValueError("Embedding 结果必须为二维矩阵")
    if vectors.shape[1] != expected_dimension:
        raise EmbeddingDimensionError(expected_dimension, int(vectors.shape[1]))
    if not np.isfinite(vectors).all():
        raise EmbeddingValueError("Embedding 结果包含 NaN 或 Inf")
    norms = np.linalg.norm(vectors, axis=1)
    if np.any(norms <= 1e-12):
        raise EmbeddingValueError("Embedding 结果包含零向量")
    return vectors / norms[:, None]


def _validate_vector(vector: np.ndarray, expected_dimension: int) -> np.ndarray:
    normalized = _validate_matrix(vector.reshape(1, -1), expected_dimension)
    return normalized[0]


class SentenceTransformerEmbeddingProvider:
    """本地 sentence-transformers 实现（默认 BAAI/bge-small-zh-v1.5）。"""

    def __init__(
        self,
        model_path: Path,
        *,
        model_name: str = "BAAI/bge-small-zh-v1.5",
        device: str = "cpu",
        batch_size: int = 16,
        dimension: int = 512,
        query_instruction: str = BGE_QUERY_INSTRUCTION,
    ) -> None:
        self.model_path = Path(model_path)
        self.model_name = model_name
        self.device = device
        self.batch_size = batch_size
        self.dimension = dimension
        self.query_instruction = query_instruction
        self._model: object | None = None
        self._lock = threading.Lock()

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def _load(self) -> object:
        """懒加载模型；只有首次向量化时才读取权重。"""
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            self._check_model_files()
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - 依赖已在 pyproject 声明
                raise EmbeddingModelUnavailableError(
                    "缺少 sentence-transformers 依赖，无法使用本地 Embedding 模型"
                ) from exc

            try:
                model = SentenceTransformer(
                    str(self.model_path),
                    device=self.device,
                    local_files_only=True,
                )
            except Exception as exc:
                raise EmbeddingModelUnavailableError(
                    f"无法加载本地 Embedding 模型 {self.model_path}：{exc}"
                ) from exc

            dimension_getter = getattr(model, "get_embedding_dimension", None)
            if dimension_getter is None:
                dimension_getter = model.get_sentence_embedding_dimension
            actual_dimension = int(dimension_getter())
            if actual_dimension != self.dimension:
                raise EmbeddingDimensionError(self.dimension, actual_dimension)
            self._model = model
            logger.info(
                "Embedding 模型加载完成 model=%s device=%s dim=%s",
                self.model_name,
                self.device,
                actual_dimension,
            )
            return model

    def _check_model_files(self) -> None:
        if not self.model_path.is_dir():
            raise EmbeddingModelUnavailableError(
                f"本地 Embedding 模型目录不存在：{self.model_path}；"
                "请按 README 将 BAAI/bge-small-zh-v1.5 下载到 data/models/"
            )
        missing = [name for name in _REQUIRED_MODEL_FILES if not (self.model_path / name).is_file()]
        has_weights = any(
            (self.model_path / name).is_file()
            for name in ("model.safetensors", "pytorch_model.bin")
        )
        if missing or not has_weights:
            detail = ", ".join(missing) if missing else "model.safetensors/pytorch_model.bin"
            raise EmbeddingModelUnavailableError(
                f"本地 Embedding 模型文件不完整（缺少 {detail}）：{self.model_path}"
            )

    def _encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if any(not text or not text.strip() for text in texts):
            raise EmbeddingError("Embedding 输入不能为空字符串")
        model = self._load()
        try:
            vectors = model.encode(  # type: ignore[attr-defined]
                texts,
                batch_size=self.batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            raise EmbeddingError(f"Embedding 计算失败：{exc}") from exc
        matrix = np.asarray(vectors, dtype=np.float32)
        normalized = _validate_matrix(matrix, self.dimension)
        return normalized.tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts)

    def embed_query(self, query: str) -> list[float]:
        if not query or not query.strip():
            raise EmbeddingError("检索问题不能为空")
        vector = self._encode([f"{self.query_instruction}{query.strip()}"])[0]
        normalized = _validate_vector(np.asarray(vector, dtype=np.float32), self.dimension)
        return normalized.tolist()
