"""pytest 公共夹具。

每个测试使用独立的临时 SQLite 文件，绝不触碰 data/app.db 演示数据库。

测试隔离（重要）：
- 在导入项目模块之前清空 DEEPSEEK_API_KEY，普通 pytest 永远不会调用真实模型；
- 注入仅用于测试的 JWT 密钥（不是任何环境的生产密钥）；
- 使用固定测试口令 + 一次性 Argon2 哈希，避免每个测试重复计算的额外开销。
"""

import os

# 必须在导入 enterprise_knowledge_agent 之前设置，环境变量优先于 .env
TEST_JWT_SECRET = "test-only-jwt-secret-key-not-for-production-0123456789"

os.environ["DEEPSEEK_API_KEY"] = ""
os.environ["AGENT_ENABLED"] = "true"
os.environ["ENVIRONMENT"] = "test"
os.environ["JWT_SECRET_KEY"] = TEST_JWT_SECRET
os.environ["AUTH_LOGIN_MAX_ATTEMPTS"] = "5"
os.environ["AUTH_LOGIN_WINDOW_SECONDS"] = "300"
os.environ["AUTH_LOGIN_LOCK_SECONDS"] = "300"

from collections.abc import Callable, Iterator  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Annotated, Any  # noqa: E402
from uuid import uuid4  # noqa: E402

import chromadb  # noqa: E402
import pytest  # noqa: E402
from fastapi import Depends  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

import enterprise_knowledge_agent.models  # noqa: E402,F401 - 注册所有 ORM 表
from enterprise_knowledge_agent.agent.dependencies import (  # noqa: E402
    get_agent_confirm_service,
    get_agent_read_service,
    get_agent_service,
    get_llm_provider,
)
from enterprise_knowledge_agent.agent.providers.mock import MockLLMProvider  # noqa: E402
from enterprise_knowledge_agent.agent.service import AgentService  # noqa: E402
from enterprise_knowledge_agent.api.main import create_app  # noqa: E402
from enterprise_knowledge_agent.auth.dependencies import (  # noqa: E402
    get_current_user,
    login_rate_limiter,
)
from enterprise_knowledge_agent.auth.passwords import hash_password  # noqa: E402
from enterprise_knowledge_agent.auth.principal import Principal  # noqa: E402
from enterprise_knowledge_agent.auth.tokens import create_access_token  # noqa: E402
from enterprise_knowledge_agent.db.base import Base  # noqa: E402
from enterprise_knowledge_agent.db.session import (  # noqa: E402
    build_engine,
    create_session_factory,
    get_db,
)
from enterprise_knowledge_agent.knowledge.dependencies import (  # noqa: E402
    get_knowledge_service,
)
from enterprise_knowledge_agent.knowledge.service import KnowledgeService  # noqa: E402
from enterprise_knowledge_agent.knowledge.vector_store import KnowledgeVectorStore  # noqa: E402
from enterprise_knowledge_agent.models.enums import UserRole  # noqa: E402
from enterprise_knowledge_agent.models.user import User  # noqa: E402
from tests.fakes import FakeEmbeddingProvider  # noqa: E402

DEFAULT_TICKET_PAYLOAD: dict[str, Any] = {
    "title": "公司 VPN 连不上",
    "description": "已重启电脑，VPN 客户端仍提示连接超时。",
    "category": "VPN",
    "priority": "HIGH",
}

TEST_PASSWORD = "Test-Password-123"
# Argon2 计算较慢；同一进程内复用同一个测试哈希即可
_TEST_PASSWORD_HASH = hash_password(TEST_PASSWORD)

ROLE_SPECS: dict[str, dict[str, str]] = {
    "ADMIN": {"username": "admin", "display_name": "测试员工", "department": "测试部"},
    "IT_SUPPORT": {"username": "support", "display_name": "IT 支持", "department": "信息技术部"},
    "EMPLOYEE": {"username": "employee", "display_name": "普通员工", "department": "市场部"},
}


@dataclass(frozen=True)
class AuthUser:
    role: str
    user: User
    principal: Principal
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass(frozen=True)
class AuthEnv:
    users: dict[str, AuthUser]

    def headers(self, role: str) -> dict[str, str]:
        return self.users[role].headers

    def principal(self, role: str) -> Principal:
        return self.users[role].principal

    def token(self, role: str) -> str:
        return self.users[role].token


@pytest.fixture(autouse=True)
def _reset_login_rate_limiter() -> Iterator[None]:
    login_rate_limiter.clear()
    yield
    login_rate_limiter.clear()


@pytest.fixture()
def engine(tmp_path: Path) -> Iterator[Engine]:
    test_engine = build_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(test_engine)
    yield test_engine
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()


@pytest.fixture()
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


@pytest.fixture()
def auth_env(session_factory: sessionmaker[Session]) -> AuthEnv:
    """创建三个固定测试账号；口令只存在于测试代码中。"""
    created: dict[str, User] = {}
    with session_factory() as db:
        for role, spec in ROLE_SPECS.items():
            user = User(
                username=spec["username"],
                display_name=spec["display_name"],
                department=spec["department"],
                role=UserRole(role),
                password_hash=_TEST_PASSWORD_HASH,
                is_active=True,
                token_version=0,
            )
            db.add(user)
            created[role] = user
        db.commit()

    users: dict[str, AuthUser] = {}
    for role, user in created.items():
        token, _expires_at = create_access_token(user)
        users[role] = AuthUser(
            role=role,
            user=user,
            principal=Principal(
                user_id=user.id,
                username=user.username,
                display_name=user.display_name,
                department=user.department,
                role=UserRole(role),
                token_version=user.token_version,
            ),
            token=token,
        )
    return AuthEnv(users=users)


def _build_client(
    session_factory: sessionmaker[Session],
    headers: dict[str, str] | None,
    overrides: dict[Any, Callable[..., Any]] | None = None,
) -> TestClient:
    app = create_app()

    def override_get_db() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    for dependency, builder in (overrides or {}).items():
        app.dependency_overrides[dependency] = builder
    # 不使用 with 语句：避免触发 lifespan 而初始化真实 data/app.db
    client = TestClient(app)
    if headers:
        client.headers.update(headers)
    return client


@pytest.fixture()
def client(session_factory: sessionmaker[Session], auth_env: AuthEnv) -> Iterator[TestClient]:
    """默认以 ADMIN 登录，保持既有工单/知识库测试的语义。"""
    test_client = _build_client(session_factory, auth_env.headers("ADMIN"))
    yield test_client
    test_client.close()


@pytest.fixture()
def anon_client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    test_client = _build_client(session_factory, None)
    yield test_client
    test_client.close()


@pytest.fixture()
def client_factory(
    session_factory: sessionmaker[Session], auth_env: AuthEnv
) -> Iterator[Callable[[str | None], TestClient]]:
    """按角色创建独立客户端；传入 None 表示未登录。"""
    created: list[TestClient] = []

    def _make(role: str | None) -> TestClient:
        headers = auth_env.headers(role) if role else None
        test_client = _build_client(session_factory, headers)
        created.append(test_client)
        return test_client

    yield _make
    for test_client in created:
        test_client.close()


@pytest.fixture()
def as_user(client: TestClient, auth_env: AuthEnv) -> Callable[[str | None], TestClient]:
    """切换默认客户端身份；None 表示清除登录头。"""

    def _switch(role: str | None) -> TestClient:
        client.headers.pop("Authorization", None)
        if role:
            client.headers["Authorization"] = f"Bearer {auth_env.token(role)}"
        return client

    return _switch


@pytest.fixture()
def fake_embedder() -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider(dimension=64)


@pytest.fixture()
def knowledge_vector_store() -> KnowledgeVectorStore:
    """测试使用内存 Chroma，不触碰 data/chroma。"""
    return KnowledgeVectorStore(
        Path("unused-in-tests"),
        collection_name=f"test_{uuid4().hex}",
        client=chromadb.EphemeralClient(),
    )


@dataclass(frozen=True)
class KnowledgeEnv:
    client: TestClient
    service_factory: Callable[[Session], KnowledgeService]
    upload_dir: Path
    vector_store: KnowledgeVectorStore
    embedder: FakeEmbeddingProvider
    auth: AuthEnv


@pytest.fixture()
def knowledge_env(
    session_factory: sessionmaker[Session],
    auth_env: AuthEnv,
    fake_embedder: FakeEmbeddingProvider,
    knowledge_vector_store: KnowledgeVectorStore,
    tmp_path: Path,
) -> Iterator[KnowledgeEnv]:
    upload_dir = tmp_path / "knowledge_uploads"

    def build_service(db: Session) -> KnowledgeService:
        return KnowledgeService(
            db,
            fake_embedder,
            knowledge_vector_store,
            upload_dir=upload_dir,
            project_root=tmp_path,
            chunk_size=200,
            chunk_overlap=40,
            max_upload_bytes=4096,
        )

    def override_service(
        db: Annotated[Session, Depends(get_db)],
    ) -> KnowledgeService:
        return build_service(db)

    test_client = _build_client(
        session_factory,
        auth_env.headers("ADMIN"),
        {get_knowledge_service: override_service},
    )
    try:
        yield KnowledgeEnv(
            client=test_client,
            service_factory=build_service,
            upload_dir=upload_dir,
            vector_store=knowledge_vector_store,
            embedder=fake_embedder,
            auth=auth_env,
        )
    finally:
        test_client.close()


@dataclass(frozen=True)
class AgentEnv:
    client: TestClient
    provider: MockLLMProvider
    service_factory: Callable[[Session], AgentService]
    session_factory: sessionmaker[Session]
    vector_store: KnowledgeVectorStore
    embedder: FakeEmbeddingProvider
    auth: AuthEnv

    @property
    def principal(self) -> Principal:
        return self.auth.principal("ADMIN")


@pytest.fixture()
def agent_env(
    session_factory: sessionmaker[Session],
    auth_env: AuthEnv,
    fake_embedder: FakeEmbeddingProvider,
    knowledge_vector_store: KnowledgeVectorStore,
    tmp_path: Path,
) -> Iterator[AgentEnv]:
    """离线 Agent 环境：Mock Provider + Fake Embedding + 内存 Chroma。"""
    upload_dir = tmp_path / "agent_knowledge_uploads"

    def build_service(db: Session) -> KnowledgeService:
        return KnowledgeService(
            db,
            fake_embedder,
            knowledge_vector_store,
            upload_dir=upload_dir,
            project_root=tmp_path,
            chunk_size=200,
            chunk_overlap=40,
            max_upload_bytes=4096,
        )

    provider = MockLLMProvider([])

    def override_service(
        db: Annotated[Session, Depends(get_db)],
    ) -> KnowledgeService:
        return build_service(db)

    def override_provider() -> MockLLMProvider:
        return provider

    def override_agent(
        db: Annotated[Session, Depends(get_db)],
        knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
        user: Annotated[Principal, Depends(get_current_user)],
    ) -> AgentService:
        return AgentService(db, provider, knowledge_service, actor=user)

    test_client = _build_client(
        session_factory,
        auth_env.headers("ADMIN"),
        {
            get_knowledge_service: override_service,
            get_llm_provider: override_provider,
            get_agent_service: override_agent,
            get_agent_confirm_service: override_agent,
            get_agent_read_service: override_agent,
        },
    )
    try:
        yield AgentEnv(
            client=test_client,
            provider=provider,
            service_factory=lambda db: AgentService(
                db, provider, build_service(db), actor=auth_env.principal("ADMIN")
            ),
            session_factory=session_factory,
            vector_store=knowledge_vector_store,
            embedder=fake_embedder,
            auth=auth_env,
        )
    finally:
        test_client.close()


@pytest.fixture()
def ticket_payload() -> dict[str, Any]:
    return dict(DEFAULT_TICKET_PAYLOAD)


@pytest.fixture()
def create_ticket(client: TestClient) -> Callable[..., dict[str, Any]]:
    """通过 API 创建工单，返回 data 部分。"""

    def _create(**overrides: Any) -> dict[str, Any]:
        payload = {**DEFAULT_TICKET_PAYLOAD, **overrides}
        response = client.post("/api/v1/tickets", json=payload)
        assert response.status_code == 201, response.text
        return response.json()["data"]

    return _create


@pytest.fixture()
def transition(client: TestClient) -> Callable[..., Any]:
    """调用状态流转接口。"""

    def _transition(ticket_id: int, target_status: str, **overrides: Any):
        payload = {
            "target_status": target_status,
            **overrides,
        }
        return client.post(f"/api/v1/tickets/{ticket_id}/transition", json=payload)

    return _transition
