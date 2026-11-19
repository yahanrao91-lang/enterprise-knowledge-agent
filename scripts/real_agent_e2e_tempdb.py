"""真实 DeepSeek + 临时数据库的 Agent 端到端验证。

只使用临时 SQLite、临时 Chroma 和真实本地 BGE；绝不写入 data/app.db。
需要本机 .env 已配置 DEEPSEEK_API_KEY。脚本不会打印密钥。

    python scripts/real_agent_e2e_tempdb.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import chromadb  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import enterprise_knowledge_agent.models  # noqa: E402,F401 - 注册 ORM 表
from enterprise_knowledge_agent.agent.exceptions import AgentError  # noqa: E402
from enterprise_knowledge_agent.agent.providers.deepseek import DeepSeekProvider  # noqa: E402
from enterprise_knowledge_agent.agent.schemas import AgentChatRequest  # noqa: E402
from enterprise_knowledge_agent.agent.service import AgentService  # noqa: E402
from enterprise_knowledge_agent.auth.passwords import hash_password  # noqa: E402
from enterprise_knowledge_agent.auth.principal import Principal  # noqa: E402
from enterprise_knowledge_agent.core.config import get_settings  # noqa: E402
from enterprise_knowledge_agent.db.base import Base  # noqa: E402
from enterprise_knowledge_agent.db.session import build_engine, create_session_factory  # noqa: E402
from enterprise_knowledge_agent.knowledge.embedding import (  # noqa: E402
    SentenceTransformerEmbeddingProvider,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService  # noqa: E402
from enterprise_knowledge_agent.knowledge.vector_store import KnowledgeVectorStore  # noqa: E402
from enterprise_knowledge_agent.models.audit_event import AuditEvent  # noqa: E402
from enterprise_knowledge_agent.models.enums import UserRole  # noqa: E402
from enterprise_knowledge_agent.models.pending_agent_action import PendingAgentAction  # noqa: E402
from enterprise_knowledge_agent.models.ticket import Ticket  # noqa: E402
from enterprise_knowledge_agent.models.user import User  # noqa: E402

VPN_DOC = """# Nebula VPN 连接超时排查（测试文档）

适用场景：员工使用 Nebula VPN 客户端时提示连接超时。

处理步骤：
1. 退出 Nebula 客户端，确认系统时间与公司时间服务器同步。
2. 重启 Nebula 客户端，并切换到“备用接入节点 A”。
3. 打开公司门户，确认当前网络可以访问内网登录页。
4. 若仍失败，提交 IT 工单，标题写明“Nebula VPN 连接超时”，并附错误截图。

注意：测试环境不要修改本机 hosts 文件，也不要关闭系统防火墙。
"""


def _print_sources(result: object) -> None:
    sources = getattr(result, "sources", [])
    print(f"sources={len(sources)}")
    for source in sources:
        print(
            "  citation="
            f"{source['citation']} document={source['document_code']} "
            f"chunk={source['chunk_index']}"
        )
        print(f"  content={source['content'][:160]}")


def _print_events(result: object) -> None:
    for event in getattr(result, "tool_events", []):
        print(
            f"  tool={event['tool_name']} status={event['status']} error={event.get('error_code')}"
        )


def main() -> int:
    settings = get_settings()
    if not settings.agent_provider_configured:
        print("未配置 DEEPSEEK_API_KEY，无法执行真实 API 验证。")
        return 2

    provider = DeepSeekProvider(
        api_key=settings.deepseek_api_key.get_secret_value(),
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
        timeout_seconds=settings.agent_llm_timeout_seconds,
        max_retries=settings.agent_llm_max_retries,
    )

    with tempfile.TemporaryDirectory(prefix="real-agent-e2e-") as temp_dir:
        root = Path(temp_dir)
        engine = build_engine(f"sqlite:///{(root / 'e2e.db').as_posix()}")
        Base.metadata.create_all(engine)
        session_factory = create_session_factory(engine)

        embedder = SentenceTransformerEmbeddingProvider(
            settings.embedding_model_path,
            model_name=settings.embedding_model_name,
            device=settings.embedding_device,
            batch_size=settings.embedding_batch_size,
            dimension=settings.embedding_dimension,
            query_instruction=settings.embedding_query_instruction,
        )
        vector_store = KnowledgeVectorStore(
            root / "chroma",
            collection_name=f"real_agent_e2e_{uuid4().hex}",
            client=chromadb.EphemeralClient(),
        )

        with session_factory() as db:
            demo_user = User(
                username="e2e-tester",
                display_name="张三",
                department="市场部",
                role=UserRole.ADMIN,
                password_hash=hash_password("E2E-Temp-Password-1234"),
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
                chunk_size=settings.chunk_size,
                chunk_overlap=settings.chunk_overlap,
            )
            ingest = knowledge.ingest_upload(
                filename="nebula-vpn-test.md",
                content=VPN_DOC.encode("utf-8"),
                title="Nebula VPN 连接超时排查（测试文档）",
                category="VPN",
                department="IT",
                document_code="KB-9001",
            )
            print(f"[1] 临时知识库已索引 {ingest.document.document_code}")

            service = AgentService(db, provider, knowledge, actor=actor)

            print("\n[2] 真实文本 + Function Calling + 知识检索")
            first = service.chat(
                AgentChatRequest(
                    message=(
                        "公司 Nebula VPN 连不上，客户端提示连接超时。"
                        "请务必先调用 search_knowledge 工具检索知识库，再根据检索结果回答。"
                    ),
                )
            )
            print(f"status={first.status}")
            print(f"reply={first.reply}")
            _print_sources(first)
            _print_events(first)

            search_events = [
                event for event in first.tool_events if event["tool_name"] == "search_knowledge"
            ]
            if not search_events:
                print("FAIL: 模型没有发起 search_knowledge Function Calling")
                return 1
            if not first.sources:
                print("FAIL: search_knowledge 没有返回真实来源")
                return 1
            citation = first.sources[0]["citation"]
            print(f"top_citation={citation}")

            print("\n[3] 真实 create_ticket 预览")
            second = service.chat(
                AgentChatRequest(
                    session_id=first.session_id,
                    message=(
                        "请现在调用 create_ticket 工具创建工单，不要直接写库。"
                        "字段如下：标题“Nebula VPN 连接超时”；"
                        "描述“已按知识库重启客户端并切换备用节点 A，仍连接超时”；"
                        "请求人张三，部门市场部，分类 VPN，优先级 HIGH。"
                    ),
                )
            )
            print(f"status={second.status}")
            print(f"reply={second.reply}")
            _print_events(second)

            if second.pending_action is None:
                print("FAIL: 模型没有生成 create_ticket 待确认操作")
                return 1

            pending = second.pending_action
            print(f"action_id={pending['action_id']} status={pending['status']}")
            print(f"preview_summary={pending['preview'].get('summary')}")
            print(f"preview_fields={pending['preview'].get('fields')}")

            ticket_before = db.scalar(select(func.count()).select_from(Ticket))
            pending_rows = db.scalar(
                select(func.count())
                .select_from(PendingAgentAction)
                .where(PendingAgentAction.status == "PENDING")
            )
            print(f"before_confirm tickets={ticket_before} pending={pending_rows}")
            if ticket_before != 0:
                print("FAIL: 确认前不应已有工单")
                return 1
            if pending_rows != 1:
                print("FAIL: 确认前应有且仅有一条 PENDING")
                return 1

            print("\n[4] 确认并执行一次")
            confirmed = service.confirm(pending["action_id"])
            ticket_after = db.scalar(select(func.count()).select_from(Ticket))
            print(f"status={confirmed.status}")
            print(f"reply={confirmed.reply}")
            print(f"result={confirmed.result}")
            print(f"after_confirm tickets={ticket_after}")
            if ticket_after != 1:
                print("FAIL: 确认后应只有一张工单")
                return 1
            ticket_no = confirmed.result.get("ticket_no")
            if not ticket_no:
                print("FAIL: 确认结果没有真实工单号")
                return 1

            print("\n[5] 重复确认")
            duplicate = service.confirm(pending["action_id"])
            ticket_duplicate = db.scalar(select(func.count()).select_from(Ticket))
            print(f"status={duplicate.status}")
            print(f"result={duplicate.result}")
            print(f"after_duplicate_confirm tickets={ticket_duplicate}")
            if duplicate.status != "already_executed":
                print("FAIL: 重复确认状态不是 already_executed")
                return 1
            if duplicate.result.get("ticket_no") != ticket_no:
                print("FAIL: 重复确认返回了不同工单号")
                return 1
            if ticket_duplicate != 1:
                print("FAIL: 重复确认产生了第二张工单")
                return 1

            audits = db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.action == "TICKET_CREATED")
            )
            print("\n[6] 结果")
            print(f"ticket_no={ticket_no}")
            print(f"ticket_created_audits={audits}")
            print("PASS: 文本、Function Calling、检索、PENDING、单次创建、幂等确认均通过")
            print("说明：本脚本使用临时 SQLite 与临时 Chroma，未写入 data/app.db。")

        engine.dispose()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AgentError as exc:
        print(f"真实 API 验证失败：{exc.code} - {exc}")
        raise SystemExit(1) from exc
