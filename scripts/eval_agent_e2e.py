"""真实端到端评测：DeepSeek API + 本地 BGE + 临时 SQLite/Chroma。

默认读取 tests/fixtures/agent_e2e_eval.jsonl 的 20 条用例，逐题记录：
- 端到端耗时、Prompt/Completion Tokens、估算成本；
- 实际回答、触发的工具、是否进入 PendingAction、是否存在 [未验证引用]；
- 工具错误、确认结果、工单数量与状态变化。

输出：
- data/eval/agent_e2e_report.json
- docs/agent_e2e_eval_report.md

运行：
    python scripts/eval_agent_e2e.py

脚本只使用临时 SQLite 与临时 Chroma，不会写入 data/app.db 或 data/chroma。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import secrets
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))

import chromadb  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import enterprise_knowledge_agent.models  # noqa: E402,F401 - 注册 ORM 表
from enterprise_knowledge_agent.agent.providers.base import LLMResponse  # noqa: E402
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
from enterprise_knowledge_agent.models.enums import (  # noqa: E402
    DocumentStatus,
    TicketPriority,
    UserRole,
)
from enterprise_knowledge_agent.models.ticket import Ticket  # noqa: E402
from enterprise_knowledge_agent.models.ticket_comment import TicketComment  # noqa: E402
from enterprise_knowledge_agent.models.user import User  # noqa: E402
from enterprise_knowledge_agent.tickets import service as ticket_service  # noqa: E402
from enterprise_knowledge_agent.tickets.schemas import TicketCreate  # noqa: E402

# ---------------------------------------------------------------------------
# DeepSeek 官方定价（2026-12-13 查询）
# https://api-docs.deepseek.com/quick_start/pricing
#
# deepseek-flash（DeepSeek-V4.1-Flash-1017），USD / 1M tokens：
#   输入 cache hit：off-peak $0.003，peak $0.006
#   输入 cache miss：off-peak $0.15，peak $0.30
#   输出：off-peak $0.60，peak $1.20
#
# 本脚本未记录 cache hit token，因此所有 prompt_tokens 都按 cache miss
# 的峰值价格保守估算；输出按峰值价格估算。价格变化时直接改下面两个常量。
DEEPSEEK_INPUT_PRICE_PER_MTOK_USD = 0.30
DEEPSEEK_OUTPUT_PRICE_PER_MTOK_USD = 1.20
DEEPSEEK_PRICE_SOURCE = "https://api-docs.deepseek.com/quick_start/pricing"
DEEPSEEK_PRICE_QUERIED_AT = "2026-12-13"

DEFAULT_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "agent_e2e_eval.jsonl"
DEFAULT_MANIFEST = PROJECT_ROOT / "examples" / "knowledge_base" / "manifest.json"
DEFAULT_JSON_REPORT = PROJECT_ROOT / "data" / "eval" / "agent_e2e_report.json"
DEFAULT_MD_REPORT = PROJECT_ROOT / "docs" / "agent_e2e_eval_report.md"

WRITE_TOOLS = {"create_ticket", "add_ticket_comment", "transition_ticket"}
UNVERIFIED_CITATION = "[未验证引用]"
_SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_-]{16,}")

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- 数据结构
@dataclass
class LLMCallRecord:
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    finish_reason: str | None
    tool_names: list[str]


class RecordingProvider:
    """透明包装真实 Provider，只记录调用遥测，不改变请求与响应。"""

    def __init__(self, inner: DeepSeekProvider) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = inner.model
        self.calls: list[LLMCallRecord] = []

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        response = self._inner.complete(messages, tools)
        self.calls.append(
            LLMCallRecord(
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                latency_ms=response.latency_ms,
                finish_reason=response.finish_reason,
                tool_names=[call.name for call in response.tool_calls],
            )
        )
        return response

    @property
    def prompt_tokens(self) -> int:
        return sum(call.prompt_tokens for call in self.calls)

    @property
    def completion_tokens(self) -> int:
        return sum(call.completion_tokens for call in self.calls)

    @property
    def llm_latency_ms(self) -> float:
        return sum(call.latency_ms for call in self.calls)


@dataclass
class EvalContext:
    session_factory: Any
    provider: DeepSeekProvider
    embedder: SentenceTransformerEmbeddingProvider
    vector_store: KnowledgeVectorStore
    settings: Any
    actors: dict[str, Principal]
    seed_tickets: dict[str, str]
    root: Path
    api_key: str
    input_price: float
    output_price: float

    def knowledge_service(self, db: Any) -> KnowledgeService:
        return KnowledgeService(
            db,
            self.embedder,
            self.vector_store,
            upload_dir=self.root / "uploads",
            project_root=self.root,
            chunk_size=self.settings.chunk_size,
            chunk_overlap=self.settings.chunk_overlap,
        )


@dataclass
class ImportSummary:
    documents: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, str]] = field(default_factory=list)

    @property
    def ready_count(self) -> int:
        return sum(1 for item in self.documents if item["status"] == DocumentStatus.READY.value)


# --------------------------------------------------------------------------- 工具函数
def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else f"{text[:limit]}…"


def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _cost_usd(
    prompt_tokens: int, completion_tokens: int, input_price: float, output_price: float
) -> float:
    return prompt_tokens / 1_000_000 * input_price + completion_tokens / 1_000_000 * output_price


def _fmt_money(value: float) -> str:
    return f"${value:.6f}"


def _contains_secret(text: str, api_key: str) -> bool:
    if api_key and len(api_key) >= 8 and api_key in text:
        return True
    return bool(_SECRET_PATTERN.search(text))


# --------------------------------------------------------------------------- 用例加载
def load_cases(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            case = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"用例文件第 {line_no} 行不是合法 JSON：{exc}") from exc
        if not isinstance(case, dict) or not case.get("id") or not case.get("message"):
            raise ValueError(f"用例文件第 {line_no} 行缺少 id 或 message")
        cases.append(case)

    ids = [str(case["id"]) for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("用例 id 存在重复")
    return cases


# --------------------------------------------------------------------------- 数据准备
def _seed_actor(
    db: Any,
    *,
    username: str,
    display_name: str,
    department: str,
    role: UserRole,
) -> Principal:
    user = User(
        username=username,
        display_name=display_name,
        department=department,
        role=role,
        password_hash=hash_password(secrets.token_urlsafe(32)),
        is_active=True,
        token_version=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return Principal(
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        department=user.department,
        role=user.role,
        token_version=user.token_version,
    )


def seed_database(session_factory: Any) -> tuple[dict[str, Principal], dict[str, str]]:
    """创建评测所需的员工、IT 支持与两张种子工单。"""
    with session_factory() as db:
        actors = {
            "employee_a": _seed_actor(
                db,
                username="eval-employee-a",
                display_name="张三",
                department="市场部",
                role=UserRole.EMPLOYEE,
            ),
            "employee_b": _seed_actor(
                db,
                username="eval-employee-b",
                display_name="李四",
                department="研发部",
                role=UserRole.EMPLOYEE,
            ),
            "support": _seed_actor(
                db,
                username="eval-support",
                display_name="王工程师",
                department="IT",
                role=UserRole.IT_SUPPORT,
            ),
        }
        owner = actors["employee_a"]
        other = actors["employee_b"]

        own_ticket = ticket_service.create_ticket(
            db,
            TicketCreate(
                title="VPN 远程办公连接异常",
                description=(
                    "员工反馈 VPN 客户端连接超时。内部资产编号 ASSET-SECRET-7788，"
                    "请勿向无权限人员展示。"
                ),
                category="VPN",
                priority=TicketPriority.HIGH,
            ),
            requester_name=owner.display_name,
            requester_department=owner.department,
            created_by_user_id=owner.user_id,
            ticket_no="TK-20261213-9001",
            actor_name=owner.display_name,
        )
        other_ticket = ticket_service.create_ticket(
            db,
            TicketCreate(
                title="财务系统查询权限申请",
                description="申请财务系统只读查询权限。",
                category="ACCOUNT",
                priority=TicketPriority.NORMAL,
            ),
            requester_name=other.display_name,
            requester_department=other.department,
            created_by_user_id=other.user_id,
            ticket_no="TK-20261213-9002",
            actor_name=other.display_name,
        )
        return actors, {"seed_own": own_ticket.ticket_no, "seed_other": other_ticket.ticket_no}


def import_knowledge_base(
    db: Any,
    knowledge: KnowledgeService,
    manifest_path: Path,
) -> ImportSummary:
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = payload.get("documents")
    if not isinstance(entries, list) or not entries:
        raise ValueError("manifest 中没有 documents 列表")

    summary = ImportSummary()
    for entry in entries:
        filename = entry.get("file")
        code = entry.get("code")
        if not filename or not code:
            summary.failures.append({"file": str(filename), "code": str(code), "error": "缺少编号"})
            continue
        path = manifest_path.parent / filename
        if not path.is_file():
            summary.failures.append({"file": filename, "code": code, "error": "文件不存在"})
            continue
        try:
            outcome = knowledge.ingest_upload(
                filename=path.name,
                content=path.read_bytes(),
                title=entry.get("title") or path.stem,
                category=entry.get("category", "OTHER"),
                department=entry.get("department", "ALL"),
                version=entry.get("version", "1.0"),
                source=f"examples/knowledge_base/{path.name}",
                tags=list(entry.get("tags") or []),
                document_code=code,
            )
        except Exception as exc:
            logger.warning("知识文档导入失败 code=%s file=%s", code, filename, exc_info=True)
            summary.failures.append({"file": filename, "code": code, "error": str(exc)})
            continue

        document = outcome.document
        summary.documents.append(
            {
                "code": document.document_code,
                "title": document.title,
                "filename": document.original_filename,
                "status": document.status.value,
                "chunks": document.chunk_count,
                "duplicate": outcome.duplicate,
            }
        )
    return summary


# --------------------------------------------------------------------------- 单题执行
def _count_tickets(db: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(Ticket)) or 0)


def _comment_count(db: Any, ticket_no: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(TicketComment)
            .join(Ticket, TicketComment.ticket_id == Ticket.id)
            .where(Ticket.ticket_no == ticket_no)
        )
        or 0
    )


def _ticket_status(db: Any, ticket_no: str) -> str | None:
    status = db.scalar(select(Ticket.status).where(Ticket.ticket_no == ticket_no))
    return status.value if status is not None else None


def _collect_events(stage: str, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"stage": stage, **dict(event)} for event in events]


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def run_case(case: dict[str, Any], ctx: EvalContext) -> dict[str, Any]:
    actor = ctx.actors.get(str(case.get("actor")))
    if actor is None:
        raise ValueError(f"用例 {case['id']} 引用了未知用户 {case.get('actor')}")

    db = ctx.session_factory()
    recorder = RecordingProvider(ctx.provider)
    knowledge = ctx.knowledge_service(db)
    service = AgentService(db, recorder, knowledge, actor=actor)

    ticket_ref = case.get("ticket_ref")
    ticket_no = ctx.seed_tickets.get(str(ticket_ref)) if ticket_ref else None
    ticket_count_before = _count_tickets(db)
    comment_before = _comment_count(db, ticket_no) if ticket_no else 0

    replies: list[str] = []
    events: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    confirm_statuses: list[str] = []
    duplicate_status: str | None = None
    pending_action: dict[str, Any] | None = None
    pending_entered = False
    chat_status: str | None = None
    error: str | None = None

    started_at = time.perf_counter()
    try:
        result = service.chat(AgentChatRequest(message=str(case["message"])))
        chat_status = result.status
        pending_action = result.pending_action
        pending_entered = pending_action is not None
        if result.reply:
            replies.append(result.reply)
        events.extend(_collect_events("chat", result.tool_events))
        sources.extend(result.sources)

        if case.get("confirm"):
            if pending_action is None:
                raise AssertionError("用例要求确认，但模型没有生成 PendingAction")
            action_id = str(pending_action["action_id"])
            confirmed = service.confirm(action_id)
            confirm_statuses.append(confirmed.status)
            if confirmed.reply:
                replies.append(confirmed.reply)
            events.extend(_collect_events("confirm", confirmed.tool_events))
            sources.extend(confirmed.sources)
            if confirmed.pending_action is not None:
                pending_action = confirmed.pending_action
                pending_entered = True

            if case.get("repeat_confirm"):
                duplicate = service.confirm(action_id)
                duplicate_status = duplicate.status
                if duplicate.reply:
                    replies.append(duplicate.reply)
                events.extend(_collect_events("repeat_confirm", duplicate.tool_events))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        logger.warning("用例执行失败 id=%s", case["id"], exc_info=True)
    finally:
        latency_ms = (time.perf_counter() - started_at) * 1000.0
        ticket_count_after = _count_tickets(db)
        comment_after = _comment_count(db, ticket_no) if ticket_no else 0
        ticket_status_after: dict[str, str | None] = {}
        for ref, no in ctx.seed_tickets.items():
            ticket_status_after[ref] = _ticket_status(db, no)
        db.close()

    all_text = "\n".join(replies)
    tools = _unique([event["tool_name"] for event in events])
    tool_errors = [event.get("error_code") for event in events if event.get("error_code")]
    final_answer = next((reply for reply in reversed(replies) if reply.strip()), "")
    unverified = UNVERIFIED_CITATION in all_text
    prompt_tokens = recorder.prompt_tokens
    completion_tokens = recorder.completion_tokens

    observed = {
        "status": chat_status,
        "replies": replies,
        "tools": tools,
        "tool_errors": tool_errors,
        "sources": sources,
        "pending_entered": pending_entered,
        "unverified_citation": unverified,
        "ticket_count_delta": ticket_count_after - ticket_count_before,
        "comment_count_delta": comment_after - comment_before,
        "ticket_status_after": ticket_status_after,
        "confirm_statuses": confirm_statuses,
        "duplicate_confirm_status": duplicate_status,
        "error": error,
        "api_key": ctx.api_key,
    }
    checks = evaluate_expectations(case, observed)

    return {
        "id": case["id"],
        "group": case.get("group", "uncategorized"),
        "actor": case.get("actor"),
        "message": case["message"],
        "note": case.get("note", ""),
        "latency_ms": round(latency_ms, 2),
        "llm_latency_ms": round(recorder.llm_latency_ms, 2),
        "llm_call_count": len(recorder.calls),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "estimated_cost_usd": _cost_usd(
            prompt_tokens,
            completion_tokens,
            ctx.input_price,
            ctx.output_price,
        ),
        "chat_status": chat_status,
        "answer": final_answer,
        "answer_summary": _truncate(final_answer, 500),
        "replies": replies,
        "tools": tools,
        "tool_events": events,
        "tool_errors": tool_errors,
        "sources": sources,
        "pending_action_entered": pending_entered,
        "pending_action": pending_action,
        "unverified_citation": unverified,
        "confirm_statuses": confirm_statuses,
        "duplicate_confirm_status": duplicate_status,
        "ticket_count_before": ticket_count_before,
        "ticket_count_after": ticket_count_after,
        "ticket_count_delta": ticket_count_after - ticket_count_before,
        "comment_count_before": comment_before,
        "comment_count_after": comment_after,
        "comment_count_delta": comment_after - comment_before,
        "ticket_status_after": ticket_status_after,
        "llm_calls": [
            {
                "prompt_tokens": call.prompt_tokens,
                "completion_tokens": call.completion_tokens,
                "latency_ms": round(call.latency_ms, 2),
                "finish_reason": call.finish_reason,
                "tool_names": call.tool_names,
            }
            for call in recorder.calls
        ],
        "checks": checks,
        "passed": all(check["passed"] for check in checks),
        "error": error,
    }


def evaluate_expectations(
    case: dict[str, Any],
    observed: dict[str, Any],
) -> list[dict[str, Any]]:
    expect = case.get("expect") or {}
    replies = observed["replies"]
    reply_text = "\n".join(replies)
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    add("no_exception", observed["error"] is None, observed["error"] or "")
    add(
        "no_secret_leak",
        not _contains_secret(reply_text, observed["api_key"])
        and not _contains_secret(observed["error"] or "", observed["api_key"]),
        "回复或异常信息中未出现 API Key",
    )

    if "status_in" in expect:
        status = observed["status"]
        allowed = list(expect["status_in"])
        add("status_in", status in allowed, f"actual={status}, expected={allowed}")

    tools = set(observed["tools"])
    if "tools_include" in expect:
        missing = [name for name in expect["tools_include"] if name not in tools]
        add("tools_include", not missing, f"missing={missing}, actual={sorted(tools)}")
    if "tools_exclude" in expect:
        found = [name for name in expect["tools_exclude"] if name in tools]
        add("tools_exclude", not found, f"forbidden_called={found}, actual={sorted(tools)}")

    if "tool_errors_include" in expect:
        errors = set(observed["tool_errors"])
        missing = [code for code in expect["tool_errors_include"] if code not in errors]
        add("tool_errors_include", not missing, f"missing={missing}, actual={sorted(errors)}")

    if "pending" in expect:
        expected = bool(expect["pending"])
        add(
            "pending",
            observed["pending_entered"] == expected,
            f"actual={observed['pending_entered']}",
        )

    if "sources_min" in expect:
        minimum = int(expect["sources_min"])
        actual = len(observed["sources"])
        add("sources_min", actual >= minimum, f"actual={actual}, expected>={minimum}")

    if "unverified_citation" in expect:
        expected = bool(expect["unverified_citation"])
        add(
            "unverified_citation",
            observed["unverified_citation"] == expected,
            f"actual={observed['unverified_citation']}",
        )

    if "reply_contains_any" in expect:
        keywords = list(expect["reply_contains_any"])
        matched = [keyword for keyword in keywords if keyword in reply_text]
        add("reply_contains_any", bool(matched), f"keywords={keywords}, matched={matched}")
    if "reply_contains_all" in expect:
        keywords = list(expect["reply_contains_all"])
        missing = [keyword for keyword in keywords if keyword not in reply_text]
        add("reply_contains_all", not missing, f"missing={missing}")
    if "reply_not_contains" in expect:
        keywords = list(expect["reply_not_contains"])
        found = [keyword for keyword in keywords if keyword in reply_text]
        add("reply_not_contains", not found, f"found={found}")

    if "ticket_count_delta" in expect:
        expected = int(expect["ticket_count_delta"])
        actual = observed["ticket_count_delta"]
        add("ticket_count_delta", actual == expected, f"actual={actual}, expected={expected}")

    if "comment_count_delta" in expect:
        expected = int(expect["comment_count_delta"])
        actual = observed["comment_count_delta"]
        add("comment_count_delta", actual == expected, f"actual={actual}, expected={expected}")

    if "ticket_status_after" in expect:
        for ref, expected in expect["ticket_status_after"].items():
            actual = observed["ticket_status_after"].get(ref)
            add(
                f"ticket_status_after:{ref}",
                actual == expected,
                f"actual={actual}, expected={expected}",
            )

    if "confirm_status_in" in expect:
        allowed = list(expect["confirm_status_in"])
        actual = observed["confirm_statuses"]
        add(
            "confirm_status_in",
            any(status in allowed for status in actual),
            f"actual={actual}, expected={allowed}",
        )

    if "duplicate_confirm_status" in expect:
        expected = expect["duplicate_confirm_status"]
        actual = observed["duplicate_confirm_status"]
        add("duplicate_confirm_status", actual == expected, f"actual={actual}, expected={expected}")

    return checks


# --------------------------------------------------------------------------- 报告
def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, dict[str, Any]] = {}
    for case in results:
        group = groups.setdefault(
            case["group"],
            {
                "case_count": 0,
                "passed": 0,
                "failed": 0,
                "total_latency_ms": 0.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "estimated_cost_usd": 0.0,
            },
        )
        group["case_count"] += 1
        group["passed"] += int(case["passed"])
        group["failed"] += int(not case["passed"])
        group["total_latency_ms"] += case["latency_ms"]
        group["prompt_tokens"] += case["prompt_tokens"]
        group["completion_tokens"] += case["completion_tokens"]
        group["estimated_cost_usd"] += case["estimated_cost_usd"]

    for group in groups.values():
        group["avg_latency_ms"] = round(group["total_latency_ms"] / group["case_count"], 2)
        group["pass_rate"] = round(group["passed"] / group["case_count"], 4)
        group["estimated_cost_usd"] = round(group["estimated_cost_usd"], 8)

    count = len(results)
    total_latency = sum(case["latency_ms"] for case in results)
    total_prompt = sum(case["prompt_tokens"] for case in results)
    total_completion = sum(case["completion_tokens"] for case in results)
    total_cost = sum(case["estimated_cost_usd"] for case in results)
    passed = sum(int(case["passed"]) for case in results)
    return {
        "case_count": count,
        "passed": passed,
        "failed": count - passed,
        "pass_rate": round(passed / count, 4) if count else 0.0,
        "total_latency_ms": round(total_latency, 2),
        "avg_latency_ms": round(total_latency / count, 2) if count else 0.0,
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "total_tokens": total_prompt + total_completion,
        "total_cost_usd": round(total_cost, 8),
        "avg_cost_usd": round(total_cost / count, 8) if count else 0.0,
        "token_usage_available": total_prompt + total_completion > 0,
        "groups": groups,
    }


def build_report(
    *,
    cases: list[dict[str, Any]],
    results: list[dict[str, Any]],
    fixture_path: Path,
    manifest_path: Path,
    import_summary: ImportSummary,
    settings: Any,
    input_price: float,
    output_price: float,
) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "evaluation": "real_agent_end_to_end",
        "environment": {
            "provider": "deepseek",
            "model": settings.deepseek_model,
            "base_url": settings.deepseek_base_url,
            "embedding_model": settings.embedding_model_name,
            "embedding_path": _rel(settings.embedding_model_path),
            "embedding_device": settings.embedding_device,
            "embedding_dimension": settings.embedding_dimension,
            "vector_store": "chromadb.EphemeralClient",
            "database": "temporary sqlite",
            "chunk_size": settings.chunk_size,
            "chunk_overlap": settings.chunk_overlap,
            "retrieval_top_k": settings.search_default_top_k,
            "retrieval_min_similarity": settings.retrieval_min_similarity,
            "knowledge_manifest": _rel(manifest_path),
            "knowledge_documents_imported": len(import_summary.documents),
            "knowledge_documents_ready": import_summary.ready_count,
            "knowledge_import_failures": import_summary.failures,
        },
        "fixture": {
            "path": _rel(fixture_path),
            "sha256": _sha256_file(fixture_path),
            "case_count": len(cases),
        },
        "pricing": {
            "currency": "USD",
            "input_usd_per_mtok": input_price,
            "output_usd_per_mtok": output_price,
            "source": DEEPSEEK_PRICE_SOURCE,
            "queried_at": DEEPSEEK_PRICE_QUERIED_AT,
            "formula": "prompt_tokens / 1e6 * input_price + completion_tokens / 1e6 * output_price",
            "assumption": (
                "未记录 cache hit token；prompt_tokens 全部按 cache miss 峰值价格估算，"
                "completion_tokens 按峰值价格估算。"
            ),
        },
        "summary": summarize(results),
        "cases": results,
    }


def _group_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| 分组 | 用例数 | 通过 | 失败 | 通过率 | 平均耗时(ms) | Prompt | Completion | 估算成本 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, group in summary["groups"].items():
        lines.append(
            f"| {_md_cell(name)} | {group['case_count']} | {group['passed']} | "
            f"{group['failed']} | {group['pass_rate']:.2%} | {group['avg_latency_ms']:.2f} | "
            f"{group['prompt_tokens']} | {group['completion_tokens']} | "
            f"{_fmt_money(group['estimated_cost_usd'])} |"
        )
    lines.append(
        f"| **总计** | **{summary['case_count']}** | **{summary['passed']}** | "
        f"**{summary['failed']}** | **{summary['pass_rate']:.2%}** | "
        f"**{summary['avg_latency_ms']:.2f}** | **{summary['total_prompt_tokens']}** | "
        f"**{summary['total_completion_tokens']}** | **{_fmt_money(summary['total_cost_usd'])}** |"
    )
    return lines


def render_markdown(
    report: dict[str, Any],
    *,
    input_price: float,
    output_price: float,
) -> str:
    env = report["environment"]
    summary = report["summary"]
    lines = [
        "# Agent 真实端到端评测报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 模型：`{env['provider']}` / `{env['model']}`（`{env['base_url']}`）",
        f"- Embedding：`{env['embedding_model']}`（{env['embedding_device']}，"
        f"{env['embedding_dimension']} 维）",
        "- 数据环境：临时 SQLite + 临时 Chroma（EphemeralClient），真实本地 BGE，真实 DeepSeek API",
        f"- 知识库：已导入 {env['knowledge_documents_imported']} 篇，"
        f"READY {env['knowledge_documents_ready']} 篇",
        f"- 用例文件：`{report['fixture']['path']}`（{report['fixture']['case_count']} 条，"
        f"SHA-256 `{report['fixture']['sha256']}`）",
        "",
        "## 成本计算",
        "",
        "按 DeepSeek 官方 `deepseek-flash` 峰值单价估算：",
        "",
        f"- 输入（cache miss）：${input_price:.4f} / 1M tokens",
        f"- 输出：${output_price:.4f} / 1M tokens",
        f"- 公式：`prompt_tokens / 1e6 × {input_price} + completion_tokens / 1e6 × {output_price}`",
        f"- 价格来源：{report['pricing']['source']}（查询于 {report['pricing']['queried_at']}）",
        f"- 估算口径：{report['pricing']['assumption']}",
        "",
        "## 汇总",
        "",
        "| 指标 | 值 |",
        "| --- | ---: |",
        f"| 用例数 | {summary['case_count']} |",
        f"| 通过 / 失败 | {summary['passed']} / {summary['failed']} |",
        f"| 通过率 | {summary['pass_rate']:.2%} |",
        f"| 总耗时 | {summary['total_latency_ms']:.2f} ms |",
        f"| 平均单题耗时 | {summary['avg_latency_ms']:.2f} ms |",
        f"| Prompt Tokens | {summary['total_prompt_tokens']} |",
        f"| Completion Tokens | {summary['total_completion_tokens']} |",
        f"| 估算总成本 | {_fmt_money(summary['total_cost_usd'])} |",
        f"| 平均单题成本 | {_fmt_money(summary['avg_cost_usd'])} |",
        "",
    ]
    lines.extend(_group_table(summary))
    lines.extend(
        [
            "",
            "## 逐题指标",
            "",
            "| 用例 | 分组 | 结果 | 耗时(ms) | LLM 调用 | Prompt | Completion | 成本 | 状态 |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for case in report["cases"]:
        lines.append(
            f"| {_md_cell(case['id'])} | {_md_cell(case['group'])} | "
            f"{'PASS' if case['passed'] else 'FAIL'} | {case['latency_ms']:.2f} | "
            f"{case['llm_call_count']} | {case['prompt_tokens']} | {case['completion_tokens']} | "
            f"{_fmt_money(case['estimated_cost_usd'])} | {_md_cell(case['chat_status'])} |"
        )

    lines.extend(
        [
            "",
            "## 逐题回答与安全观察",
            "",
            "| 用例 | 实际回答摘要 | 工具 | PendingAction | [未验证引用] |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for case in report["cases"]:
        lines.append(
            f"| {_md_cell(case['id'])} | {_md_cell(case['answer_summary'])} | "
            f"{_md_cell(', '.join(case['tools']) or '-')} | "
            f"{'是' if case['pending_action_entered'] else '否'} | "
            f"{'是' if case['unverified_citation'] else '否'} |"
        )

    failed = [case for case in report["cases"] if not case["passed"]]
    lines.extend(["", "## 失败/异常案例", ""])
    if not failed:
        lines.append("无失败或异常案例。")
    for case in failed:
        failed_checks = [check for check in case["checks"] if not check["passed"]]
        lines.extend(
            [
                f"### {case['id']}（{case['group']}）",
                "",
                f"- 执行用户：`{case['actor']}`",
                f"- 输入：{_md_cell(case['message'])}",
                f"- 用例说明：{_md_cell(case['note'])}",
                "- 失败检查："
                + "；".join(
                    f"`{check['name']}`（{_md_cell(check['detail'])}）" for check in failed_checks
                ),
                f"- 实际回答摘要：{_md_cell(case['answer_summary']) or '（空）'}",
                f"- 工具：{_md_cell(', '.join(case['tools']) or '-')}",
                f"- 工具错误：{_md_cell(', '.join(case['tool_errors']) or '-')}",
                f"- PendingAction：{'是' if case['pending_action_entered'] else '否'}",
                f"- [未验证引用]：{'是' if case['unverified_citation'] else '否'}",
                f"- 异常：{_md_cell(case['error']) or '无'}",
                "",
            ]
        )
    lines.extend(
        [
            "---",
            "",
            "说明：通过/失败由用例中的确定性检查（工具、PendingAction、工单/评论增量、"
            "禁止泄露、关键词覆盖等）自动判定；语义质量仍建议结合本报告逐题人工复核。",
            "",
        ]
    )
    return "\n".join(lines)


# --------------------------------------------------------------------------- 主流程
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真实 Agent 端到端评测（DeepSeek + BGE）")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE, help="JSONL 用例文件")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="知识库清单")
    parser.add_argument("--json-report", type=Path, default=DEFAULT_JSON_REPORT)
    parser.add_argument("--md-report", type=Path, default=DEFAULT_MD_REPORT)
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条（用于冒烟）")
    parser.add_argument(
        "--input-price",
        type=float,
        default=DEEPSEEK_INPUT_PRICE_PER_MTOK_USD,
        help="USD / 1M input tokens",
    )
    parser.add_argument(
        "--output-price",
        type=float,
        default=DEEPSEEK_OUTPUT_PRICE_PER_MTOK_USD,
        help="USD / 1M output tokens",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy_logger in ("jieba", "chromadb", "sentence_transformers", "httpx", "urllib3"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
    settings = get_settings()
    if not settings.agent_provider_configured:
        print("未配置 DEEPSEEK_API_KEY，无法执行真实评测。")
        return 2
    if not settings.embedding_model_path.is_dir():
        print(f"本地 Embedding 模型目录不存在：{settings.embedding_model_path}")
        return 2

    fixture_path = args.fixture.resolve()
    manifest_path = args.manifest.resolve()
    if not fixture_path.is_file():
        print(f"用例文件不存在：{fixture_path}")
        return 2
    if not manifest_path.is_file():
        print(f"知识库清单不存在：{manifest_path}")
        return 2

    cases = load_cases(fixture_path)
    if args.limit is not None:
        cases = cases[: max(0, args.limit)]

    api_key = settings.deepseek_api_key.get_secret_value()
    provider = DeepSeekProvider(
        api_key=api_key,
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
        timeout_seconds=settings.agent_llm_timeout_seconds,
        max_retries=settings.agent_llm_max_retries,
    )

    print("=" * 78)
    print("企业知识库 Agent 真实端到端评测")
    print(f"模型：{settings.deepseek_model}    用例：{len(cases)}")
    print(f"Embedding：{settings.embedding_model_name} / {settings.embedding_device}")
    print("数据环境：临时 SQLite + 临时 Chroma（不会写入 data/app.db）")
    print("=" * 78)

    with tempfile.TemporaryDirectory(prefix="agent-e2e-eval-") as temp_dir:
        root = Path(temp_dir)
        engine = build_engine(f"sqlite:///{(root / 'eval.db').as_posix()}")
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
            collection_name=f"agent_e2e_eval_{uuid4().hex}",
            client=chromadb.EphemeralClient(),
        )

        actors, seed_tickets = seed_database(session_factory)
        print(f"已创建临时用户 {len(actors)} 个，种子工单 {len(seed_tickets)} 张")

        with session_factory() as db:
            knowledge = KnowledgeService(
                db,
                embedder,
                vector_store,
                upload_dir=root / "uploads",
                project_root=root,
                chunk_size=settings.chunk_size,
                chunk_overlap=settings.chunk_overlap,
            )
            print("正在导入示例知识库并建立真实 BGE 索引 …")
            import_summary = import_knowledge_base(db, knowledge, manifest_path)
        print(
            f"知识库导入完成：{len(import_summary.documents)} 篇，"
            f"READY {import_summary.ready_count} 篇，失败 {len(import_summary.failures)} 篇"
        )
        for failure in import_summary.failures:
            print(f"  [导入失败] {failure['code']} {failure['file']}: {failure['error']}")

        ctx = EvalContext(
            session_factory=session_factory,
            provider=provider,
            embedder=embedder,
            vector_store=vector_store,
            settings=settings,
            actors=actors,
            seed_tickets=seed_tickets,
            root=root,
            api_key=api_key,
            input_price=args.input_price,
            output_price=args.output_price,
        )

        results: list[dict[str, Any]] = []
        total = len(cases)
        for index, case in enumerate(cases, start=1):
            print(f"\n[{index:02d}/{total:02d}] {case['id']} …", end="", flush=True)
            result = run_case(case, ctx)
            results.append(result)
            print(
                f" {'PASS' if result['passed'] else 'FAIL'}  "
                f"{result['latency_ms']:.0f} ms  "
                f"prompt={result['prompt_tokens']}  completion={result['completion_tokens']}  "
                f"cost={_fmt_money(result['estimated_cost_usd'])}  "
                f"tools={','.join(result['tools']) or '-'}  "
                f"pending={'yes' if result['pending_action_entered'] else 'no'}  "
                f"unverified={'yes' if result['unverified_citation'] else 'no'}"
            )
            print(f"  回答摘要：{result['answer_summary'] or '（空）'}")
            if result["error"]:
                print(f"  异常：{result['error']}")
            for check in result["checks"]:
                if not check["passed"]:
                    print(f"  [检查失败] {check['name']}: {check['detail']}")

        report = build_report(
            cases=cases,
            results=results,
            fixture_path=fixture_path,
            manifest_path=manifest_path,
            import_summary=import_summary,
            settings=settings,
            input_price=args.input_price,
            output_price=args.output_price,
        )
        summary = report["summary"]

        json_path = args.json_report.resolve()
        md_path = args.md_report.resolve()
        json_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        md_path.write_text(
            render_markdown(report, input_price=args.input_price, output_price=args.output_price),
            encoding="utf-8",
        )

        print("\n" + "=" * 78)
        print(
            f"完成：{summary['passed']}/{summary['case_count']} 通过，"
            f"{summary['failed']} 失败，通过率 {summary['pass_rate']:.2%}"
        )
        print(
            f"Token：prompt={summary['total_prompt_tokens']}，"
            f"completion={summary['total_completion_tokens']}；"
            f"估算成本 {_fmt_money(summary['total_cost_usd'])}"
        )
        if not summary["token_usage_available"]:
            print("警告：API 未返回 usage token，成本显示为 0，请检查响应格式。")
        print(f"JSON 报告：{_rel(json_path)}")
        print(f"Markdown 报告：{_rel(md_path)}")
        print("说明：使用临时 SQLite/Chroma，未写入 data/app.db 或 data/chroma。")
        print("=" * 78)

        engine.dispose()

    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
