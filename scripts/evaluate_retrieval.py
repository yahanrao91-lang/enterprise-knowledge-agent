"""使用真实 BGE 模型与本地 Chroma 评测混合检索。

指标按“文档级来源”计算：
  Recall@K        前 K 个不同来源文档中命中的相关文档数 / 相关文档总数
  MRR@10          第一个相关来源文档排名的倒数均值
  Top-K 来源正确率 前 K 个来源中存在至少一个相关文档的查询占比
  Top-1 来源正确率 排名第一的来源文档属于相关文档的查询占比

用法：
    python scripts/evaluate_retrieval.py
    python scripts/evaluate_retrieval.py --top-k 10 --output data/eval/report.json
"""

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sqlalchemy import select  # noqa: E402

from enterprise_knowledge_agent.core.config import get_settings  # noqa: E402
from enterprise_knowledge_agent.core.logging import configure_logging  # noqa: E402
from enterprise_knowledge_agent.db.session import SessionLocal  # noqa: E402
from enterprise_knowledge_agent.knowledge.dependencies import (  # noqa: E402
    get_embedding_provider,
    get_vector_store,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService  # noqa: E402
from enterprise_knowledge_agent.models.document import Document  # noqa: E402
from enterprise_knowledge_agent.models.enums import DocumentStatus  # noqa: E402

DEFAULT_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "retrieval_eval.jsonl"
DEFAULT_MANIFEST = PROJECT_ROOT / "examples" / "knowledge_base" / "manifest.json"


def load_queries(path: Path) -> list[dict[str, Any]]:
    queries: list[dict[str, Any]] = []
    seen: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            query_id = str(item.get("id") or f"Q{line_number:03d}")
            query = str(item.get("query") or "").strip()
            relevant = [str(code) for code in item.get("relevant") or []]
            if not query or not relevant:
                raise ValueError(f"第 {line_number} 行缺少 query 或 relevant")
            if query_id in seen:
                raise ValueError(f"重复的查询编号：{query_id}")
            seen.add(query_id)
            queries.append(
                {
                    "id": query_id,
                    "query": query,
                    "relevant": relevant,
                    "category": item.get("category"),
                }
            )
    if not queries:
        raise ValueError("评测集为空")
    return queries


def document_ranking(results: list[Any]) -> list[str]:
    """按 chunk 融合顺序去重为文档级排名。"""
    ranking: list[str] = []
    for result in results:
        if result.document_code not in ranking:
            ranking.append(result.document_code)
    return ranking


def compute_metrics(
    ranking: list[str],
    relevant: list[str],
    *,
    k: int,
) -> dict[str, float]:
    relevant_set = set(relevant)
    top_k = ranking[:k]
    hits = [code for code in top_k if code in relevant_set]
    recall = len(hits) / len(relevant_set) if relevant_set else 0.0
    top1 = 1.0 if ranking and ranking[0] in relevant_set else 0.0
    any_hit = 1.0 if hits else 0.0

    reciprocal_rank = 0.0
    for rank, code in enumerate(ranking[:k], start=1):
        if code in relevant_set:
            reciprocal_rank = 1.0 / rank
            break
    return {
        "recall": recall,
        "top1_accuracy": top1,
        "any_hit": any_hit,
        "reciprocal_rank": reciprocal_rank,
    }


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return ordered[index]


def evaluate(
    queries: list[dict[str, Any]],
    *,
    top_k: int,
    verbose: bool,
    fixture_path: Path,
) -> dict[str, Any]:
    settings = get_settings()
    session = SessionLocal()
    try:
        service = KnowledgeService(
            session,
            get_embedding_provider(),
            get_vector_store(),
        )
        ready_codes = set(
            session.scalars(
                select(Document.document_code).where(Document.status == DocumentStatus.READY)
            ).all()
        )
        referenced = {code for item in queries for code in item["relevant"]}
        missing = sorted(referenced - ready_codes)
        if missing:
            raise RuntimeError(
                "以下评测所需文档尚未导入或状态不是 READY："
                + ", ".join(missing)
                + "；请先运行 scripts/import_knowledge.py"
            )

        records: list[dict[str, Any]] = []
        latencies: list[float] = []
        status_counts: dict[str, int] = {}
        for item in queries:
            started = time.perf_counter()
            outcome = service.search(item["query"], top_k=top_k)
            elapsed_ms = (time.perf_counter() - started) * 1000
            latencies.append(elapsed_ms)
            ranking = document_ranking(outcome.results)
            metrics = compute_metrics(ranking, item["relevant"], k=top_k)
            status_counts[outcome.status] = status_counts.get(outcome.status, 0) + 1
            record = {
                "id": item["id"],
                "query": item["query"],
                "relevant": item["relevant"],
                "ranking": ranking,
                "top_chunks": [
                    {
                        "rank": result.fused_rank,
                        "document_code": result.document_code,
                        "citation": result.citation,
                        "heading": result.heading,
                        "semantic_rank": result.semantic_rank,
                        "keyword_rank": result.keyword_rank,
                        "similarity": (
                            round(result.semantic_similarity, 4)
                            if result.semantic_similarity is not None
                            else None
                        ),
                    }
                    for result in outcome.results
                ],
                "status": outcome.status,
                "elapsed_ms": round(elapsed_ms, 2),
                **{key: round(value, 4) for key, value in metrics.items()},
            }
            records.append(record)
            if verbose:
                hit_mark = "PASS" if metrics["any_hit"] else "MISS"
                print(
                    f"[{hit_mark}] {item['id']} {item['query']} "
                    f"ranking={ranking[:3]} relevant={item['relevant']}"
                )

        count = len(records)
        summary = {
            "query_count": count,
            "recall_at_3": round(
                sum(compute_metrics(r["ranking"], r["relevant"], k=3)["recall"] for r in records)
                / count,
                4,
            ),
            "recall_at_5": round(
                sum(compute_metrics(r["ranking"], r["relevant"], k=5)["recall"] for r in records)
                / count,
                4,
            ),
            "mrr_at_10": round(
                sum(
                    compute_metrics(r["ranking"], r["relevant"], k=10)["reciprocal_rank"]
                    for r in records
                )
                / count,
                4,
            ),
            "top1_source_accuracy": round(sum(r["top1_accuracy"] for r in records) / count, 4),
            f"top{top_k}_any_hit": round(sum(r["any_hit"] for r in records) / count, 4),
            "status_counts": status_counts,
            "latency_ms": {
                "avg": round(sum(latencies) / count, 2),
                "p50": round(percentile(latencies, 0.50), 2),
                "p95": round(percentile(latencies, 0.95), 2),
                "max": round(max(latencies), 2),
            },
        }

        manifest_version = None
        manifest_sha256 = None
        if DEFAULT_MANIFEST.is_file():
            manifest_bytes = DEFAULT_MANIFEST.read_bytes()
            manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
            manifest_version = json.loads(manifest_bytes.decode("utf-8")).get("version")

        report = {
            "generated_at": datetime.now(UTC).isoformat(),
            "evaluation": "hybrid_retrieval_document_level",
            "dataset": {
                "path": str(fixture_path),
                "version": "1.0.0",
                "sha256": hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
                "query_count": count,
            },
            "knowledge_base": {
                "manifest_version": manifest_version,
                "manifest_sha256": manifest_sha256,
                "ready_documents": len(ready_codes),
                "vector_count": get_vector_store().count(),
            },
            "model": {
                "name": settings.embedding_model_name,
                "path": str(settings.embedding_model_path),
                "device": settings.embedding_device,
                "dimension": settings.embedding_dimension,
                "query_instruction": settings.embedding_query_instruction,
            },
            "vector_store": {
                "backend": "chromadb.PersistentClient",
                "path": str(settings.chroma_dir),
                "collection": settings.chroma_collection,
                "metric": "cosine",
            },
            "retrieval": {
                "mode": "semantic+bm25+rrf",
                "top_k": top_k,
                "candidate_multiplier": settings.search_candidate_multiplier,
                "rrf_k": settings.rrf_k,
                "min_similarity": settings.retrieval_min_similarity,
                "chunk_size": settings.chunk_size,
                "chunk_overlap": settings.chunk_overlap,
            },
            "metrics": summary,
            "queries": records,
        }
        return report
    finally:
        session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="评测本地 RAG 混合检索")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "eval" / "retrieval_report.json",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    if args.top_k < 10:
        parser.error("top-k 至少为 10，MRR@10 才有意义")
    configure_logging()
    queries = load_queries(args.fixture)
    print(f"评测问题：{len(queries)} 条；top_k={args.top_k}")
    print("正在加载本地模型并执行检索，请稍候……")
    report = evaluate(
        queries,
        top_k=args.top_k,
        verbose=args.verbose,
        fixture_path=args.fixture.resolve(),
    )

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    metrics = report["metrics"]
    print()
    print(f"Recall@3:          {metrics['recall_at_3']:.4f}")
    print(f"Recall@5:          {metrics['recall_at_5']:.4f}")
    print(f"MRR@10:            {metrics['mrr_at_10']:.4f}")
    print(f"Top-1 来源正确率:  {metrics['top1_source_accuracy']:.4f}")
    print(f"Top-{args.top_k} 任一来源命中率: {metrics[f'top{args.top_k}_any_hit']:.4f}")
    print(f"检索状态分布:      {metrics['status_counts']}")
    print(f"平均 / P95 耗时:   {metrics['latency_ms']['avg']} / {metrics['latency_ms']['p95']} ms")
    print(f"报告已写入：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
