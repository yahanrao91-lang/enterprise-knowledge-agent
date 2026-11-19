"""测试专用的确定性 Embedding 实现。

绝不被生产代码引用；普通 pytest 不会加载真实模型或访问网络。
"""

import hashlib
import math
import re

_TOKEN_PATTERN = re.compile(r"[a-z0-9]+|[一-鿿]")


class FakeEmbeddingProvider:
    """基于词元哈希的确定性归一化向量。"""

    model_name = "fake-test-embedding"

    def __init__(self, dimension: int = 64) -> None:
        self.dimension = dimension
        self.calls: list[str] = []

    def _embed(self, text: str) -> list[float]:
        self.calls.append(text)
        vector = [0.0] * self.dimension
        for token in _TOKEN_PATTERN.findall(text.lower()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0:
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._embed(query)


class FailingEmbeddingProvider(FakeEmbeddingProvider):
    """用于验证索引失败路径。"""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        from enterprise_knowledge_agent.knowledge.exceptions import EmbeddingError

        raise EmbeddingError("测试注入的 Embedding 失败")


class ConstantEmbeddingProvider(FakeEmbeddingProvider):
    """所有文本共享同一向量，用于测试低质量/无区分场景。"""

    def _embed(self, text: str) -> list[float]:
        self.calls.append(text)
        vector = [0.0] * self.dimension
        vector[0] = 1.0
        return vector
