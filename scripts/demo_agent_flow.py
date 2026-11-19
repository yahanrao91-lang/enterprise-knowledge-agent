"""离线演示 Agent 全链路：检索 → 引用 → 预览 → 确认 → 创建工单。

使用临时 SQLite、Fake Embedding、内存 Chroma 和 MockLLMProvider，
不访问 DeepSeek，不读写 data/app.db。普通演示可直接运行：

    python scripts/demo_agent_flow.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import chromadb  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from tests.fakes import FakeEmbeddingProvider  # noqa: E402

import enterprise_knowledge_agent.models  # noqa: E402,F401 - 注册 ORM 表
from enterprise_knowledge_agent.agent.providers.base import LLMResponse, LLMToolCall  # noqa: E402
from enterprise_knowledge_agent.agent.providers.mock import MockLLMProvider  # noqa: E402
from enterprise_knowledge_agent.agent.schemas import AgentChatRequest  # noqa: E402
from enterprise_knowledge_agent.agent.service import AgentService  # noqa: E402
from enterprise_knowledge_agent.auth.passwords import hash_password  # noqa: E402
from enterprise_knowledge_agent.auth.principal import Principal  # noqa: E402
from enterprise_knowledge_agent.db.base import Base  # noqa: E402
from enterprise_knowledge_agent.db.session import build_engine, create_session_factory  # noqa: E402
from enterprise_knowledge_agent.knowledge.service import KnowledgeService  # noqa: E402
from enterprise_knowledge_agent.knowledge.vector_store import KnowledgeVectorStore  # noqa: E402
from enterprise_knowledge_agent.models.enums import UserRole  # noqa: E402
from enterprise_knowledge_agent.models.ticket import Ticket  # noqa: E402
from enterprise_knowledge_agent.models.user import User  # noqa: E402

VPN_DOC = """# VPN 无法连接排查

1. 确认账号未被锁定，并重新登录 VPN 客户端。
2. 重启客户端；仍失败时切换至备用接入地址。
3. 检查本地网络是否能访问公司门户。
4. 以上步骤无效时，请提交 IT 工单并附上错误截图。
"""

TICKET_ARGS = {
    "title": "VPN 无法连接",
    "description": "已按知识库步骤重启客户端并切换接入地址，仍提示连接超时。",
    "category": "VPN",
    "priority": "HIGH",
}


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="agent-demo-") as temp_dir:
        root = Path(temp_dir)
        engine = build_engine(f"sqlite:///{(root / 'demo.db').as_posix()}")
        Base.metadata.create_all(engine)
        session_factory = create_session_factory(engine)
        embedder = FakeEmbeddingProvider(dimension=64)
        vector_store = KnowledgeVectorStore(
            root / "chroma",
            collection_name="agent_demo",
            client=chromadb.EphemeralClient(),
        )

        with session_factory() as db:
            demo_user = User(
                username="demo",
                display_name="张三",
                department="市场部",
                role=UserRole.ADMIN,
                password_hash=hash_password("Demo-Password-1234"),
                is_active=True,
                token_version=0,
            )
            db.add(demo_user)
            db.commit()
            db.refresh(demo_user)
            actor = Principal(
                user_id=demo_user.id,
                username=demo_user.username,
                display_name=demo_user.display_name,
                department=demo_user.department,
                role=demo_user.role,
                token_version=demo_user.token_version,
            )
            knowledge = KnowledgeService(
                db,
                embedder,
                vector_store,
                upload_dir=root / "uploads",
                project_root=root,
                chunk_size=200,
                chunk_overlap=40,
            )
            outcome = knowledge.ingest_upload(
                filename="vpn-guide.md",
                content=VPN_DOC.encode("utf-8"),
                title="VPN 无法连接排查",
                category="VPN",
                department="IT",
                document_code="KB-9001",
            )
            print(f"[1] 已索引文档 {outcome.document.document_code}")

            retrieval = knowledge.search("VPN 连不上怎么办", top_k=3)
            if not retrieval.results:
                raise SystemExit("演示失败：知识库没有检索结果")
            top = retrieval.results[0]
            citation = top.citation
            print(f"[2] 检索到 {len(retrieval.results)} 条结果，citation={citation}")

            provider = MockLLMProvider(
                [
                    LLMResponse(
                        content=None,
                        tool_calls=(
                            LLMToolCall(
                                id="call_search_1",
                                name="search_knowledge",
                                arguments=json.dumps(
                                    {"query": "VPN 连不上怎么办", "top_k": 3},
                                    ensure_ascii=False,
                                ),
                            ),
                        ),
                        finish_reason="tool_calls",
                    ),
                    LLMResponse(
                        content=(
                            "请先确认账号未锁定并重启 VPN 客户端，再尝试备用接入地址。"
                            f"如果仍然失败，建议提交 IT 工单。来源：{citation}"
                        ),
                        finish_reason="stop",
                    ),
                    LLMResponse(
                        content=None,
                        tool_calls=(
                            LLMToolCall(
                                id="call_create_1",
                                name="create_ticket",
                                arguments=json.dumps(TICKET_ARGS, ensure_ascii=False),
                            ),
                        ),
                        finish_reason="tool_calls",
                    ),
                    LLMResponse(
                        content="工单已创建，IT 服务台会根据优先级处理。",
                        finish_reason="stop",
                    ),
                ]
            )
            service = AgentService(db, provider, knowledge, actor=actor)

            first = service.chat(
                AgentChatRequest(
                    message="公司 VPN 连不上，怎么办？",
                )
            )
            print(f"[3] 回答状态={first.status}")
            print(f"[4] sources={len(first.sources)} 条：{first.sources[0]['citation']}")
            print(f"[5] 回答：{first.reply}")

            second = service.chat(
                AgentChatRequest(
                    session_id=first.session_id,
                    message="请帮我创建工单，标题 VPN 无法连接，优先级 HIGH。",
                )
            )
            if second.pending_action is None:
                raise SystemExit("演示失败：没有生成待确认操作")
            action = second.pending_action
            print(f"[6] 待确认操作 {action['action_id']} 状态={action['status']}")
            print(f"[7] 预览：{action['preview']['summary']}")

            before = db.scalar(select(func.count()).select_from(Ticket))
            confirmed = service.confirm(action["action_id"])
            after = db.scalar(select(func.count()).select_from(Ticket))
            print(f"[8] 确认结果状态={confirmed.status}")
            print(f"[9] 回复：{confirmed.reply}")
            print(f"[10] 工单号={confirmed.result['ticket_no']}，工单表 {before} -> {after}")

            duplicate = service.confirm(action["action_id"])
            print(f"[11] 重复确认状态={duplicate.status}，工单号={duplicate.result['ticket_no']}")

        engine.dispose()
        print("[12] 演示完成；未访问真实 DeepSeek，未触碰 data/app.db。")


if __name__ == "__main__":
    main()
