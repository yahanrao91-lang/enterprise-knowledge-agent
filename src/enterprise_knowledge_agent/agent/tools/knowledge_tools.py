"""知识检索工具：直接调用既有 KnowledgeService，不经过 HTTP。"""

from typing import Any

from enterprise_knowledge_agent.agent.tools.context import ToolContext, ToolOutcome
from enterprise_knowledge_agent.agent.tools.schemas import SearchKnowledgeArgs

_SNIPPET_LIMIT = 1200


def search_knowledge(ctx: ToolContext, args: SearchKnowledgeArgs) -> ToolOutcome:
    outcome = ctx.knowledge_service.search(
        args.query,
        top_k=args.top_k,
        category=args.category,
    )
    results: list[dict[str, Any]] = []
    for result in outcome.results:
        source = {
            "document_id": result.document_id,
            "document_code": result.document_code,
            "document_title": result.document_title,
            "filename": result.filename,
            "chunk_uid": result.chunk_uid,
            "chunk_index": result.chunk_index,
            "page_number": result.page_number,
            "citation": result.citation,
            "content": result.content[:_SNIPPET_LIMIT],
        }
        # 服务端独立收集来源，绝不采用模型编造的引用
        ctx.add_source(source)
        results.append(source)

    return ToolOutcome(
        data={
            "status": outcome.status,
            "note": outcome.note,
            "query": args.query,
            "result_count": len(results),
            "results": results,
        }
    )
