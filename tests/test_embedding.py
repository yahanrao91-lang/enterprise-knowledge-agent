"""Embedding provider 测试（不下载真实模型）。"""

import math
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from enterprise_knowledge_agent.knowledge.embedding import (
    BGE_QUERY_INSTRUCTION,
    SentenceTransformerEmbeddingProvider,
    _validate_matrix,
)
from enterprise_knowledge_agent.knowledge.exceptions import (
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingModelUnavailableError,
    EmbeddingValueError,
)
from tests.fakes import ConstantEmbeddingProvider, FakeEmbeddingProvider


def _model_dir(tmp_path: Path) -> Path:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    for name in (
        "config.json",
        "modules.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "vocab.txt",
        "model.safetensors",
    ):
        (model_dir / name).write_text("{}", encoding="utf-8")
    return model_dir


def _install_fake_sentence_transformers(monkeypatch, model_class) -> None:
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = model_class  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)


def test_fake_provider_is_deterministic_and_normalized() -> None:
    provider = FakeEmbeddingProvider(dimension=32)

    first = provider.embed_documents(["VPN 无法连接"])
    second = provider.embed_documents(["VPN 无法连接"])
    query = provider.embed_query("VPN 无法连接")

    assert first == second
    assert query == first[0]
    assert len(first[0]) == 32
    assert math.isclose(sum(value * value for value in first[0]), 1.0, rel_tol=1e-6)


def test_fake_provider_handles_empty_and_constant() -> None:
    assert FakeEmbeddingProvider().embed_documents([]) == []
    constant = ConstantEmbeddingProvider(dimension=8)
    assert constant.embed_documents(["a", "b"]) == [[1.0] + [0.0] * 7] * 2


def test_provider_loads_local_model_and_prefixes_query(monkeypatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    class FakeModel:
        def __init__(self, path: str, **kwargs: object) -> None:
            seen["path"] = path
            seen["kwargs"] = kwargs

        def get_embedding_dimension(self) -> int:
            return 512

        def encode(self, texts: list[str], **kwargs: object) -> np.ndarray:
            seen["texts"] = texts
            return np.ones((len(texts), 512), dtype=np.float32)

    _install_fake_sentence_transformers(monkeypatch, FakeModel)
    provider = SentenceTransformerEmbeddingProvider(_model_dir(tmp_path))

    documents = provider.embed_documents(["文档内容"])
    query = provider.embed_query("VPN 连不上")

    assert provider.is_loaded
    assert len(documents[0]) == 512
    assert math.isclose(sum(value * value for value in documents[0]), 1.0, rel_tol=1e-6)
    assert seen["texts"] == [f"{BGE_QUERY_INSTRUCTION}VPN 连不上"]
    assert query and len(query) == 512
    assert seen["kwargs"]["local_files_only"] is True


def test_provider_rejects_missing_directory(tmp_path: Path) -> None:
    provider = SentenceTransformerEmbeddingProvider(tmp_path / "missing")

    with pytest.raises(EmbeddingModelUnavailableError):
        provider.embed_documents(["text"])


def test_provider_rejects_incomplete_model_files(tmp_path: Path) -> None:
    model_dir = tmp_path / "incomplete"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    provider = SentenceTransformerEmbeddingProvider(model_dir)

    with pytest.raises(EmbeddingModelUnavailableError) as exc_info:
        provider.embed_documents(["text"])

    assert "不完整" in str(exc_info.value)


def test_provider_reports_missing_dependency(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    provider = SentenceTransformerEmbeddingProvider(_model_dir(tmp_path))

    with pytest.raises(EmbeddingModelUnavailableError):
        provider.embed_documents(["text"])


def test_provider_wraps_model_load_failure(monkeypatch, tmp_path: Path) -> None:
    class BrokenModel:
        def __init__(self, *args: object, **kwargs: object) -> None:
            raise RuntimeError("weights corrupted")

    _install_fake_sentence_transformers(monkeypatch, BrokenModel)
    provider = SentenceTransformerEmbeddingProvider(_model_dir(tmp_path))

    with pytest.raises(EmbeddingModelUnavailableError):
        provider.embed_documents(["text"])


def test_provider_detects_dimension_mismatch(monkeypatch, tmp_path: Path) -> None:
    class WrongDimModel:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get_embedding_dimension(self) -> int:
            return 8

        def encode(self, texts: list[str], **kwargs: object) -> np.ndarray:
            return np.ones((len(texts), 8), dtype=np.float32)

    _install_fake_sentence_transformers(monkeypatch, WrongDimModel)
    provider = SentenceTransformerEmbeddingProvider(_model_dir(tmp_path))

    with pytest.raises(EmbeddingDimensionError):
        provider.embed_documents(["text"])


def test_provider_rejects_non_finite_vectors(monkeypatch, tmp_path: Path) -> None:
    class NaNModel:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get_embedding_dimension(self) -> int:
            return 512

        def encode(self, texts: list[str], **kwargs: object) -> np.ndarray:
            return np.full((len(texts), 512), np.nan, dtype=np.float32)

    _install_fake_sentence_transformers(monkeypatch, NaNModel)
    provider = SentenceTransformerEmbeddingProvider(_model_dir(tmp_path))

    with pytest.raises(EmbeddingValueError):
        provider.embed_documents(["text"])


def test_provider_rejects_empty_input(tmp_path: Path) -> None:
    provider = SentenceTransformerEmbeddingProvider(tmp_path / "missing")
    with pytest.raises(EmbeddingError):
        provider.embed_documents([""])


def test_validate_matrix_rules() -> None:
    with pytest.raises(EmbeddingValueError):
        _validate_matrix(np.ones(5, dtype=np.float32), 5)
    with pytest.raises(EmbeddingDimensionError):
        _validate_matrix(np.ones((2, 3), dtype=np.float32), 5)
    with pytest.raises(EmbeddingValueError):
        _validate_matrix(np.zeros((1, 5), dtype=np.float32), 5)
    with pytest.raises(EmbeddingValueError):
        _validate_matrix(np.full((1, 5), np.inf, dtype=np.float32), 5)
    normalized = _validate_matrix(np.full((1, 5), 2.0, dtype=np.float32), 5)
    assert math.isclose(float(np.linalg.norm(normalized)), 1.0, rel_tol=1e-6)
