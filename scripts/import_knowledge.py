"""导入示例知识库到本地 SQLite + Chroma。

用法：
    python scripts/import_knowledge.py            # 增量导入，重复内容自动跳过
    python scripts/import_knowledge.py --dry-run  # 只校验清单，不写数据库
    python scripts/import_knowledge.py --reindex  # 已存在文档重建索引

脚本会先执行 Alembic 迁移，再逐篇调用 KnowledgeService，确保与 API 使用
完全相同的解析、切分、向量化和混合索引逻辑。
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sqlalchemy import select  # noqa: E402

from enterprise_knowledge_agent.core.config import get_settings  # noqa: E402
from enterprise_knowledge_agent.core.logging import configure_logging  # noqa: E402
from enterprise_knowledge_agent.db.migrations import upgrade_database  # noqa: E402
from enterprise_knowledge_agent.db.session import SessionLocal  # noqa: E402
from enterprise_knowledge_agent.knowledge.dependencies import (  # noqa: E402
    get_embedding_provider,
    get_vector_store,
)
from enterprise_knowledge_agent.knowledge.exceptions import KnowledgeError  # noqa: E402
from enterprise_knowledge_agent.knowledge.parsing.base import (  # noqa: E402
    ensure_allowed_extension,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService  # noqa: E402
from enterprise_knowledge_agent.knowledge.utils import is_within_directory  # noqa: E402
from enterprise_knowledge_agent.models.document import Document  # noqa: E402

DEFAULT_MANIFEST = PROJECT_ROOT / "examples" / "knowledge_base" / "manifest.json"


def load_manifest(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    documents = payload.get("documents")
    if not isinstance(documents, list) or not documents:
        raise KnowledgeError("manifest 中没有 documents 列表")
    codes = [entry.get("code") for entry in documents]
    if len(codes) != len(set(codes)):
        raise KnowledgeError("manifest 中存在重复的文档编号")
    return documents


def validate_entries(
    base_dir: Path, entries: list[dict[str, Any]]
) -> list[tuple[Path, dict[str, Any]]]:
    resolved: list[tuple[Path, dict[str, Any]]] = []
    for entry in entries:
        filename = entry.get("file")
        code = entry.get("code")
        if not filename or not code:
            raise KnowledgeError(f"manifest 条目缺少 file 或 code：{entry}")
        path = (base_dir / filename).resolve()
        if not is_within_directory(path, base_dir):
            raise KnowledgeError(f"清单中的文件路径越界：{filename}")
        if not path.is_file():
            raise KnowledgeError(f"示例文档不存在：{filename}")
        ensure_allowed_extension(path.name)
        resolved.append((path, entry))
    return resolved


def import_documents(
    entries: list[tuple[Path, dict[str, Any]]],
    *,
    reindex: bool,
) -> int:
    session = SessionLocal()
    failures = 0
    try:
        service = KnowledgeService(
            session,
            get_embedding_provider(),
            get_vector_store(),
        )
        for path, entry in entries:
            code = entry["code"]
            content = path.read_bytes()
            try:
                outcome = service.ingest_upload(
                    filename=path.name,
                    content=content,
                    title=entry.get("title") or path.stem,
                    category=entry.get("category", "OTHER"),
                    department=entry.get("department", "ALL"),
                    version=entry.get("version", "1.0"),
                    source=entry.get("source") or f"examples/knowledge_base/{path.name}",
                    tags=list(entry.get("tags") or []),
                    document_code=code,
                )
            except KnowledgeError as exc:
                failures += 1
                print(f"[FAIL] {code:<8} {path.name}: {exc}")
                continue

            existing = outcome.document
            if existing.document_code != code:
                failures += 1
                print(
                    f"[WARN] {path.name} 内容已存在，但编号为 {existing.document_code}，"
                    f"与清单 {code} 不一致；跳过。"
                )
                continue

            if outcome.duplicate and reindex:
                service.reindex_document(existing.id)
                existing = service.get_document(existing.id)
                print(f"[REINDEX] {code:<8} chunks={existing.chunk_count} {path.name}")
                continue

            if outcome.duplicate:
                print(
                    f"[SKIP] {code:<8} {existing.status.value:<8} "
                    f"chunks={existing.chunk_count} {path.name}"
                )
            else:
                print(
                    f"[OK]   {code:<8} {existing.status.value:<8} "
                    f"chunks={existing.chunk_count} {path.name}"
                )
    finally:
        session.close()

    settings = get_settings()
    print()
    print(f"数据库：{settings.database_url}")
    print(f"Chroma：{settings.chroma_dir} / {settings.chroma_collection}")
    print(f"模型：{settings.embedding_model_path}")
    if failures:
        print(f"失败或跳过异常文档：{failures}")
        return 1
    print("导入完成，未发现编号冲突。")
    return 0


def dry_run(entries: list[tuple[Path, dict[str, Any]]]) -> int:
    upgrade_database()
    session = SessionLocal()
    try:
        for path, entry in entries:
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            existing = session.scalar(select(Document).where(Document.content_sha256 == sha))
            if existing is None:
                action = "NEW"
            elif existing.document_code == entry["code"]:
                action = "SKIP"
            else:
                action = f"CODE-MISMATCH({existing.document_code})"
            print(f"[{action}] {entry['code']:<8} {path.name}")
    finally:
        session.close()
    print(f"共 {len(entries)} 篇，dry-run 未写入数据。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入示例知识库")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="知识库清单路径",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只检查文件与导入状态，不写入数据库",
    )
    parser.add_argument(
        "--reindex",
        action="store_true",
        help="对已导入文档重建索引",
    )
    args = parser.parse_args(argv)

    configure_logging()
    manifest_path = args.manifest.resolve()
    entries = load_manifest(manifest_path)
    resolved = validate_entries(manifest_path.parent, entries)
    print(f"清单：{manifest_path}")
    print(f"文档数量：{len(resolved)}")
    if args.dry_run:
        return dry_run(resolved)
    upgrade_database()
    return import_documents(resolved, reindex=args.reindex)


if __name__ == "__main__":
    raise SystemExit(main())
