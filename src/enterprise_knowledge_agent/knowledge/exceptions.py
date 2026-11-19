"""知识库领域异常。

与工单模块一样，领域层只表达语义，HTTP 状态码由 API 层统一映射。
"""


class KnowledgeError(Exception):
    """知识库领域异常基类。"""


class UnsupportedFileTypeError(KnowledgeError):
    """文件扩展名不在允许列表内。"""

    def __init__(self, filename: str, allowed: tuple[str, ...]) -> None:
        self.filename = filename
        self.allowed = allowed
        super().__init__(f"不支持的文件类型：{filename}；允许：{', '.join(allowed)}")


class FileTooLargeError(KnowledgeError):
    """上传文件超过大小限制。"""

    def __init__(self, size: int, max_bytes: int) -> None:
        self.size = size
        self.max_bytes = max_bytes
        super().__init__(f"文件大小 {size} 字节超过限制 {max_bytes} 字节")


class EmptyDocumentError(KnowledgeError):
    """文档没有可索引的文本内容。"""


class DocumentEncodingError(KnowledgeError):
    """文本文件无法按支持的编码解码。"""

    def __init__(self, filename: str, encodings: tuple[str, ...]) -> None:
        self.filename = filename
        self.encodings = encodings
        super().__init__(f"无法解码文本文件 {filename}；已尝试编码：{', '.join(encodings)}")


class ScannedPdfError(KnowledgeError):
    """PDF 没有文本层（扫描件），本系统不支持 OCR。"""

    def __init__(self, filename: str) -> None:
        self.filename = filename
        super().__init__(
            f"PDF {filename} 没有可提取的文本层，可能是扫描件；"
            "本系统不支持 OCR，请上传带文本层的 PDF 或先进行 OCR 转换"
        )


class DocumentParseError(KnowledgeError):
    """文档解析失败。"""

    def __init__(self, filename: str, reason: str) -> None:
        self.filename = filename
        self.reason = reason
        super().__init__(f"解析文档 {filename} 失败：{reason}")


class DocumentNotFoundError(KnowledgeError):
    """知识文档不存在。"""

    def __init__(self, document_id: int) -> None:
        self.document_id = document_id
        super().__init__(f"知识文档 {document_id} 不存在")


class DocumentStateError(KnowledgeError):
    """当前文档状态不允许执行该操作。"""

    def __init__(self, document_id: int, status: str, action: str, reason: str) -> None:
        self.document_id = document_id
        self.status = status
        self.action = action
        self.reason = reason
        super().__init__(f"文档 {document_id} 当前状态为 {status}，无法{action}：{reason}")


class EmbeddingError(KnowledgeError):
    """Embedding 计算失败基类。"""


class EmbeddingModelUnavailableError(EmbeddingError):
    """本地模型缺失或无法加载；绝不回退到假实现。"""


class EmbeddingDimensionError(EmbeddingError):
    """模型输出维度与配置不一致。"""

    def __init__(self, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(f"Embedding 维度不匹配：配置 {expected}，模型输出 {actual}")


class EmbeddingValueError(EmbeddingError):
    """Embedding 结果包含 NaN/Inf 或为零向量。"""


class VectorStoreError(KnowledgeError):
    """向量库操作失败。"""


class SearchError(KnowledgeError):
    """检索失败。"""


class ConsistencyError(KnowledgeError):
    """跨存储（SQLite 与向量库）一致性操作失败。"""


class KnowledgePersistenceError(KnowledgeError):
    """知识库数据库写入失败（已回滚）。"""
