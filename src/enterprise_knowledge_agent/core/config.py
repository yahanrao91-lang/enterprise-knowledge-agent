"""应用配置。

配置优先级：环境变量 > `.env` 文件 > 下面定义的默认值。
所有配置项都通过 pydantic-settings 校验，避免启动阶段出现隐式错误。
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# config.py 位于 src/enterprise_knowledge_agent/core/，向上四级即项目根目录
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = PROJECT_ROOT / "data"
LOGS_DIR = PROJECT_ROOT / "logs"


class Settings(BaseSettings):
    """集中管理应用运行配置。"""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "企业智能知识库与 AI 工单处理 Agent"
    app_version: str = "0.4.0"
    environment: str = "local"
    debug: bool = False

    api_v1_prefix: str = "/api/v1"

    # 默认使用项目 data/ 目录下的 SQLite 文件；数据库文件不会提交 Git
    database_url: str = f"sqlite:///{(DATA_DIR / 'app.db').as_posix()}"

    log_level: str = "INFO"
    log_to_file: bool = True

    # ---------------- 知识库 / RAG ----------------
    knowledge_dir: Path = DATA_DIR / "knowledge"
    knowledge_upload_dir: Path = DATA_DIR / "knowledge" / "uploads"
    chroma_dir: Path = DATA_DIR / "chroma"
    chroma_collection: str = "enterprise_knowledge"

    embedding_model_name: str = "BAAI/bge-small-zh-v1.5"
    embedding_model_path: Path = DATA_DIR / "models" / "bge-small-zh-v1.5"
    embedding_device: str = "cpu"
    embedding_batch_size: int = 16
    embedding_dimension: int = 512
    embedding_query_instruction: str = "为这个句子生成表示以用于检索相关文章："

    chunk_size: int = 600
    chunk_overlap: int = 100

    upload_max_bytes: int = 15 * 1024 * 1024
    search_default_top_k: int = 5
    search_max_top_k: int = 20
    search_candidate_multiplier: int = 3
    rrf_k: int = 60
    retrieval_min_similarity: float = 0.30

    # ---------------- 第三阶段：AI Agent / DeepSeek ----------------
    # SecretStr 防止配置对象被打印时泄露密钥
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"

    agent_enabled: bool = True
    agent_max_tool_rounds: int = 5
    agent_max_tool_calls: int = 5
    agent_history_message_limit: int = 12
    agent_pending_action_ttl_minutes: int = 10
    agent_llm_timeout_seconds: float = 45.0
    # 仅重试无副作用的模型 API 请求；工具执行从不自动重试
    agent_llm_max_retries: int = 2

    # ---------------- 第四阶段：认证与 RBAC ----------------
    # 不提供代码内置默认密钥；未配置时认证接口安全失败（503）。
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 30
    auth_login_max_attempts: int = 5
    auth_login_window_seconds: int = 300
    auth_login_lock_seconds: int = 300

    @property
    def agent_provider_configured(self) -> bool:
        """仅表示是否配置了密钥，绝不返回密钥内容。"""
        return bool(self.deepseek_api_key and self.deepseek_api_key.get_secret_value().strip())

    @property
    def jwt_configured(self) -> bool:
        """JWT 密钥至少 32 字符；不返回密钥本身。"""
        if not self.jwt_secret_key:
            return False
        return len(self.jwt_secret_key.get_secret_value().strip()) >= 32

    @field_validator(
        "knowledge_dir",
        "knowledge_upload_dir",
        "chroma_dir",
        "embedding_model_path",
        mode="after",
    )
    @classmethod
    def _resolve_relative_paths(cls, value: Path) -> Path:
        """把相对路径固定到项目根目录，避免受启动工作目录影响。"""
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @model_validator(mode="after")
    def _validate_chunk_settings(self) -> "Settings":
        if self.chunk_size < 100:
            raise ValueError("chunk_size 不能小于 100")
        if self.chunk_overlap < 0 or self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap 必须大于等于 0 且小于 chunk_size")
        if self.embedding_dimension <= 0:
            raise ValueError("embedding_dimension 必须为正数")
        if self.search_default_top_k < 1 or self.search_max_top_k < self.search_default_top_k:
            raise ValueError("检索 top_k 配置不合法")
        if self.rrf_k < 1:
            raise ValueError("rrf_k 必须为正数")
        if not 1 <= self.agent_max_tool_rounds <= 10:
            raise ValueError("agent_max_tool_rounds 必须在 1 到 10 之间")
        if not 1 <= self.agent_max_tool_calls <= 20:
            raise ValueError("agent_max_tool_calls 必须在 1 到 20 之间")
        if not 1 <= self.agent_history_message_limit <= 50:
            raise ValueError("agent_history_message_limit 必须在 1 到 50 之间")
        if not 1 <= self.agent_pending_action_ttl_minutes <= 1440:
            raise ValueError("agent_pending_action_ttl_minutes 必须在 1 到 1440 之间")
        if not 1 <= self.agent_llm_timeout_seconds <= 300:
            raise ValueError("agent_llm_timeout_seconds 必须在 1 到 300 秒之间")
        if not 0 <= self.agent_llm_max_retries <= 5:
            raise ValueError("agent_llm_max_retries 必须在 0 到 5 之间")
        if not self.deepseek_base_url.startswith(("https://", "http://")):
            raise ValueError("deepseek_base_url 必须以 http:// 或 https:// 开头")
        if not self.deepseek_model.strip():
            raise ValueError("deepseek_model 不能为空")
        if self.jwt_algorithm not in {"HS256", "HS384", "HS512"}:
            raise ValueError("jwt_algorithm 只允许 HS256 / HS384 / HS512")
        if not 5 <= self.jwt_access_token_expire_minutes <= 1440:
            raise ValueError("jwt_access_token_expire_minutes 必须在 5 到 1440 分钟之间")
        if not 3 <= self.auth_login_max_attempts <= 20:
            raise ValueError("auth_login_max_attempts 必须在 3 到 20 之间")
        if not 30 <= self.auth_login_window_seconds <= 3600:
            raise ValueError("auth_login_window_seconds 必须在 30 到 3600 秒之间")
        if not 30 <= self.auth_login_lock_seconds <= 86400:
            raise ValueError("auth_login_lock_seconds 必须在 30 到 86400 秒之间")
        return self

    @field_validator("database_url", mode="after")
    @classmethod
    def _resolve_relative_sqlite_path(cls, value: str) -> str:
        """把 sqlite:///./data/app.db 这类相对路径固定到项目根目录。

        这样无论从哪个工作目录启动服务，都会使用同一个数据库文件。
        """
        prefix = "sqlite:///"
        if not value.startswith(prefix):
            return value
        raw_path = value[len(prefix) :]
        if raw_path in (":memory:", "") or Path(raw_path).is_absolute():
            return value
        resolved = (PROJECT_ROOT / raw_path).resolve()
        return f"{prefix}{resolved.as_posix()}"


@lru_cache
def get_settings() -> Settings:
    """返回进程内唯一的配置实例（便于测试时清理缓存）。"""
    return Settings()


settings = get_settings()
