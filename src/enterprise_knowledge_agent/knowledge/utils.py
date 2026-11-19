"""知识库文件与哈希工具。"""

import hashlib
import re
from pathlib import Path

_UNSAFE_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MAX_FILENAME_LENGTH = 200


def sanitize_filename(filename: str) -> str:
    """仅保留文件名本身，移除路径与控制字符，防止路径穿越。"""
    normalized = (filename or "").replace("\\", "/")
    name = Path(normalized).name.strip()
    name = _UNSAFE_CONTROL.sub("", name)
    if name in {"", ".", ".."}:
        return "document"
    return name[:_MAX_FILENAME_LENGTH]


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def is_within_directory(path: Path, directory: Path) -> bool:
    """校验 path 解析后仍位于 directory 内。"""
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False
