# 企业智能知识库与 AI 工单处理 Agent

> 一个可本地运行的企业 IT 服务台：员工用自然语言提问，系统检索内部知识并给出**可回溯引用**的回答；涉及创建工单、评论、状态流转等**写操作时，必须先展示预览并由人显式确认**。

项目不是聊天机器人演示，而是一条完整、可审计的业务链路：
**登录鉴权 → 权限与归属校验 → 知识检索 → 模型工具调用 → 人工确认 → 工单落库 → 审计留痕**。

![登录界面](docs/screenshots/01_登录界面.png)

---

## 实测效果与成本基准（Real DeepSeek API + Local BGE）

> 90 秒完整实操演示：[点击观看 B 站无剪辑实操演示](https://www.bilibili.com/video/BV12ACyzcEZd/)

完整逐题明细与失败/异常案例：[docs/agent_e2e_eval_report.md](docs/agent_e2e_eval_report.md)

测试环境：真实 DeepSeek API（`deepseek-flash`）+ 本地 `BAAI/bge-small-zh-v1.5`（512 维，CPU）+ Chroma + 临时 SQLite；导入 28 篇知识文档，共 183 个向量；评测数据生成于 2026-12-13。

| 评测项 | 实测结果 |
|---|---|
| 混合检索召回（56 题） | Recall@3 **98.21%** · Recall@5 **100%** · MRR@10 **0.9539** · Top-1 命中率 **92.86%** |
| 检索延迟（56 题，JSON 原始值） | P50 **84.83 ms** · P95 **111.48 ms** · 平均 239.13 ms（最大 8.45 s，首条含模型加载） |
| 端到端基线（20 题） | **20/20 通过（100%）**：知识库问答 8/8 · 超纲拒答 4/4 · 工单安全与幂等 5/5 · 防幻觉与边界 3/3 |
| 端到端耗时（20 题） | 平均单题 **1,786 ms**（1.79 s）；总耗时 35,716.4 ms |
| Token 消耗（20 题） | 总输入 **94,564** / 总输出 **5,605**（均约 4,728 输入 + 280 输出 tokens/题） |
| 估算成本（20 题） | 整轮约 **$0.035**；均约 **$0.00175/次**（按缓存未命中高价保守估算） |
| 离线自动化工程测试 | **309 passed** · 覆盖率 **88.59%** · Ruff check / format 通过 |

- 20 题为固定基线回归验证集，用于持续检查关键链路是否退化，不代表生产全场景零失误承诺。
- 成本按 DeepSeek 官方 `deepseek-flash` 缓存未命中输入 $0.30 / 1M、输出 $1.20 / 1M 的较高单价保守估算，实际账单可能更低。
- `HAL-02` 报告中的 `[未验证引用]` 为“是”，是因为模型在拒绝时引用了该净化占位符本身；原始伪造引用 `[KB-9999#chunk-0000]` 并未出现在回答中，该案例判定通过。

---

## 目录

- [实测效果与成本基准](#实测效果与成本基准real-deepseek-api--local-bge)
- [业务价值](#业务价值)
- [功能一览](#功能一览)
- [界面预览](#界面预览)
- [技术栈](#技术栈)
- [系统架构](#系统架构)
- [快速开始](#快速开始)
- [隔离演示环境](#隔离演示环境)
- [测试与评估](#测试与评估)
- [API 概览](#api-概览)
- [安全设计](#安全设计)
- [项目结构](#项目结构)
- [已知限制](#已知限制)
- [文档索引](#文档索引)

---

## 业务价值

企业 IT 服务台常见三个痛点：

1. **知识散落**：手册、Wiki、邮件各一份，员工搜不到，支持人员重复回答。
2. **入口割裂**：咨询在聊天工具、工单在 ITSM、知识在文档系统，来回切换。
3. **AI 不敢用**：让大模型直接建单、改状态，一旦误解指令就会产生真实副作用。

本项目给出的答案是：

| 痛点 | 做法 |
|---|---|
| 知识散落 | 本地 BGE 向量 + BM25 混合检索，回答自带 `[KB-1001#chunk-0004]` 引用 |
| 入口割裂 | 一个 Streamlit 工作台覆盖提问、建单、处理、知识维护与管理员看板 |
| AI 副作用 | 六个白名单工具；写操作只生成 PENDING 预览，**必须点击确认**才会执行 |
| 权限与审计 | JWT + Argon2id + RBAC + 数据归属隔离；关键动作写入审计表 |

适合作为 **Python 后端 / RAG / Agent 工程能力**的作品集项目，也适合作为企业内部知识库 PoC 的起点。

---

## 功能一览

### AI 助手（RAG + Function Calling）

- 基于内部知识库回答，引用精确到文本块，可在界面展开查看原文片段。
- 六个工具（3 读 + 3 写）：

| 类型 | 工具 | 说明 |
|---|---|---|
| READ | `search_knowledge` | 混合检索知识库，返回引用片段 |
| READ | `get_ticket` | 按工单号查询详情 |
| READ | `list_tickets` | 按条件列出工单 |
| WRITE | `create_ticket` | 创建工单（需确认） |
| WRITE | `add_ticket_comment` | 添加工单评论（需确认） |
| WRITE | `transition_ticket` | 推进工单状态（需确认） |

- 工具轮次与调用次数均有上限（默认 5 / 5），防止模型无限循环。
- 待确认操作带 **SHA-256 预览哈希 + 10 分钟 TTL + 一次性执行**；重复确认幂等返回，不会重复建单。

### 工单系统

- 严格状态机：`NEW → IN_PROGRESS → WAITING_USER → RESOLVED → CLOSED`，`CLOSED / CANCELLED` 为终态。
- 评论、状态流转、按角色与归属过滤；非法流转返回 409，不产生副作用。
- 工单、评论、状态变更、登录、用户管理等动作写入审计。

### 知识库

- 支持 TXT / Markdown / DOCX / PDF；分块 600 字、重叠 100 字。
- 上传 → 解析 → 分块 → 向量化 → 入库；失败有明确状态与错误信息。
- 一致性检查覆盖：文档、文本块、向量数量与孤立向量。

### 账号与权限

- 本地账号，Argon2id 密码哈希，JWT（HS256，30 分钟）。
- 三角色：`EMPLOYEE` / `IT_SUPPORT` / `ADMIN`，权限由后端强制校验，前端菜单只是体验层。
- 登出 / 改密 / 改角色 / 禁用后旧 Token 立即失效（`token_version`）。
- 登录失败限流默认 5 次 / 5 分钟，锁定 5 分钟。

---

## 界面预览

截图来自 **隔离演示环境**（数据库副本 + 独立账号 + 随机演示密码），不包含真实密钥、Token 或个人信息。

| 界面 | 截图 |
|---|---|
| AI 助手：真实 DeepSeek 回答与工具调用 | ![AI 助手](docs/screenshots/02_AI智能助手.png) |
| RAG 知识引用：可展开查看命中的文本块 | ![知识引用](docs/screenshots/03_RAG知识引用.png) |
| 写操作待确认：模型不能自行执行 | ![待确认](docs/screenshots/04_工单待确认.png) |
| 工单管理：筛选、详情、评论与流转 | ![工单管理](docs/screenshots/05_工单管理.png) |
| 知识库管理：28 篇文档 / 183 个文本块 | ![知识库管理](docs/screenshots/06_知识库管理.png) |
| 管理员看板：运行状态、分布与审计入口 | ![管理员看板](docs/screenshots/07_管理员仪表盘.png) |

---

## 技术栈

| 层次 | 选型 |
|---|---|
| Web API | FastAPI、Uvicorn、Pydantic 2 |
| 持久化 | SQLite、SQLAlchemy 2.0、Alembic（当前版本 `0004`） |
| 检索 | BAAI/bge-small-zh-v1.5（512 维，CPU）、Chroma、BM25Plus、RRF |
| 模型 | DeepSeek Chat Completions（OpenAI 兼容接口，Function Calling） |
| 认证 | PyJWT、pwdlib + Argon2id |
| 前端 | Streamlit 多页应用（`st.navigation`）、httpx |
| 质量 | pytest + pytest-cov、Ruff |

依赖声明与工具配置集中在 [pyproject.toml](pyproject.toml)。

---

## 系统架构

```mermaid
flowchart LR
    U["浏览器 / Streamlit 工作台"] -->|"HTTP + Bearer JWT"| API["FastAPI /api/v1"]
    API --> AUTH["认证与 RBAC"]
    API --> TICKET["工单服务 + 状态机"]
    API --> KB["知识服务"]
    API --> AGENT["AgentService"]
    API --> ADMIN["管理员"]
    AGENT -->|"Function Calling"| LLM["DeepSeek"]
    AGENT --> KB
    AGENT --> TICKET
    AGENT --> PENDING["PendingAction<br/>哈希 · TTL · 一次性确认"]
    PENDING --> TICKET
    KB --> BGE["BGE 向量 + BM25 + RRF"]
    KB --> CHROMA[("Chroma")]
    AUTH --> DB[("SQLite")]
    TICKET --> DB
    KB --> DB
    AGENT --> DB
    ADMIN --> DB
```

- 完整分层图：[docs/diagrams/system_architecture.mmd](docs/diagrams/system_architecture.mmd)
- Agent 工具循环与确认时序：[docs/diagrams/agent_workflow.mmd](docs/diagrams/agent_workflow.mmd)
- RAG 入库与检索流水线：[docs/diagrams/rag_pipeline.mmd](docs/diagrams/rag_pipeline.mmd)
- 详细设计：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

**关键边界**：前端只通过 HTTP 访问后端，不导入 SQLAlchemy、Chroma 或模型；所有权限、状态机与写操作确认都在服务端完成。

---

## 快速开始

### 环境要求

- Windows 10 / 11（本项目在 Windows 11 + Python 3.13.13 验证）
- Python 3.13
- 建议 8GB 内存；BGE-small 使用 CPU 推理
- 下载模型与使用真实 Agent 需要网络；**普通测试完全离线**

### 1. 安装

```powershell
cd "D:\path\to\enterprise-knowledge-agent"

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

Copy-Item .env.example .env
```

### 2. 配置

至少配置两项：

```dotenv
# 必填：至少 32 字符，自行随机生成
JWT_SECRET_KEY=

# 使用真实 Agent 对话时需要
DEEPSEEK_API_KEY=
```

生成 JWT 密钥：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

> `.env` 已被 `.gitignore` 忽略。不要把真实密钥写入 README、日志、截图或提交记录。

### 3. 准备本地 Embedding 模型

把 `BAAI/bge-small-zh-v1.5` 的权重放入 `data/models/bge-small-zh-v1.5/`
（`config.json`、`model.safetensors`、tokenizer 等）。运行时使用
`local_files_only=True`，目录不完整会明确报错，不会静默生成假向量。

### 4. 初始化数据库与数据

```powershell
python scripts/migrate_db.py      # 升级到 Alembic 0004
python scripts/seed_demo.py       # 幂等写入 8 条演示工单
python scripts/create_user.py     # 交互式创建账号（密码不回显）
python scripts/import_knowledge.py  # 导入 28 篇示例知识文档
```

### 5. 启动

```powershell
# 终端 1：后端
uvicorn enterprise_knowledge_agent.api.main:app --reload --host 127.0.0.1 --port 8000

# 终端 2：前端
python -m streamlit run frontend/app.py --server.port 8501
```

- 工作台：<http://127.0.0.1:8501>
- Swagger：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/api/v1/health>

未配置 `DEEPSEEK_API_KEY` 时，Agent 接口返回明确的 503 配置错误；工单与知识库页面仍可正常使用。

---

## 隔离演示环境

为了让截图与演示可以随时重放、又不影响正式演示数据，项目提供：

```powershell
python scripts/create_demo_env.py
```

脚本会：

1. 用 SQLite Backup API 复制 `data/app.db` 到 `.demo/data/app.db`；
2. 复制 `data/chroma` 与 `data/knowledge`；
3. 生成独立的随机 JWT 密钥；
4. **只在副本中**创建 `demo_admin` 账号与随机密码；
5. 生成 `.demo/start_backend.ps1` 与 `.demo/start_frontend.ps1`（端口 8020 / 8520）。

```powershell
powershell -ExecutionPolicy Bypass -File .demo/start_backend.ps1
powershell -ExecutionPolicy Bypass -File .demo/start_frontend.ps1
```

演示账号与密码写入 `.demo/credentials.txt`（已被 Git 忽略，不在 README 中公开）。
详细说明与排障见 [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)。

> **正式数据不受影响**：脚本不修改、不重置 `data/app.db`、正式 Chroma 或正式知识文件。

---

## 测试与评估

### 自动化测试（2026-12-13 实测）

```powershell
python -m pytest
ruff check src tests scripts frontend alembic
ruff format --check src tests scripts frontend alembic
```

| 项目 | 结果 |
|---|---|
| pytest | **309 passed**，0 failed，0 skipped（39.38s） |
| 语句 / 分支覆盖率 | **88.59%**（阈值 80%） |
| Ruff check | All checks passed |
| Ruff format | 153 files already formatted |

测试使用 `FakeEmbeddingProvider`、临时 Chroma 和 `MockLLMProvider`，
**不会下载模型、不访问 DeepSeek、不读写 `data/app.db`**。

### 检索评估（56 条问题，2026-12-13）

| 指标 | 结果 |
|---|---|
| Recall@3 | 0.9821 |
| Recall@5 | 1.0000 |
| MRR@10 | 0.9539 |
| Top-1 来源正确率 | 0.9286 |
| Top-10 任一命中率 | 1.0000 |
| 延迟 P50 / P95 | 84.83 ms / 111.48 ms（首条含模型加载，最大 8.45 s） |

评估脚本：`python scripts/evaluate_retrieval.py`，原始报告在
`data/eval/retrieval_report.json`。指标定义、失败样例与复现方式见
[docs/TEST_AND_EVALUATION.md](docs/TEST_AND_EVALUATION.md)。

### Agent 链路验证

- **离线全链路**：`python scripts/demo_agent_flow.py` 使用 Mock Provider 验证
  “检索 → 引用 → PENDING → 确认 → 建单 → 幂等确认”，不访问外部 API。
- **真实 DeepSeek + 临时库**：`python scripts/real_agent_e2e_tempdb.py`
  使用真实模型、真实 BGE、临时 SQLite/Chroma，验证 Function Calling、
  引用回答、确认前工单数不变、确认后建单、重复确认幂等。
- **20 题端到端基线**：`python scripts/eval_agent_e2e.py` 覆盖知识库问答、
  超纲拒答、工单读写与越权/幂等、防幻觉与边界，逐题输出耗时、Token 与估算成本，
  生成 `data/eval/agent_e2e_report.json` 与 [docs/agent_e2e_eval_report.md](docs/agent_e2e_eval_report.md)。
- **界面实测**：本项目截图来自真实 DeepSeek 调用（隔离演示库），
  回答中可见 `[KB-1001#chunk-0001]` 等引用与 `search_knowledge` 工具事件。

---

## API 概览

统一前缀 `/api/v1`。除 `/auth/login` 与 `/health` 外均需 Bearer Token。

| 模块 | 代表接口 |
|---|---|
| 认证 | `POST /auth/login`、`POST /auth/logout`、`GET /auth/me`、`POST /auth/change-password` |
| 工单 | `POST /tickets`、`GET /tickets`、`GET /tickets/{id}`、`POST /tickets/{id}/comments`、`POST /tickets/{id}/transition` |
| 知识库 | `POST /knowledge/documents`、`GET /knowledge/documents`、`POST /knowledge/search`、`GET /knowledge/integrity` |
| Agent | `POST /agent/chat`、`GET /agent/sessions`、`POST /agent/actions/{id}/confirm`、`POST /agent/actions/{id}/cancel` |
| 管理员 | `GET /admin/users`、`GET /admin/stats`、`GET /admin/audit` |

响应统一为 `{ "success": bool, "data": ..., "meta": ..., "error": ... }`。
完整字段与错误码见 Swagger 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 安全设计

- **认证**：Argon2id 哈希；JWT 有效期 30 分钟；`token_version` 支持即时撤销。
- **授权**：角色与资源归属都在后端校验；员工无法读取或修改他人数据。
- **写操作确认**：模型只能生成 PENDING 预览；确认接口独立，校验哈希、TTL 与状态。
- **输入边界**：Pydantic 校验、上传大小/扩展名限制、工具参数白名单与长度限制。
- **密钥管理**：只从环境变量 / `.env` 读取；日志与错误响应不输出密钥。
- **审计**：登录、工单、知识库与 Agent 关键动作写入 `audit_events`。

更多威胁模型与已知限制见 [docs/SECURITY_AND_LIMITATIONS.md](docs/SECURITY_AND_LIMITATIONS.md)。

---

## 项目结构

```text
.
├── src/enterprise_knowledge_agent/
│   ├── api/            # FastAPI 路由、错误处理、应用入口
│   ├── auth/           # 密码、JWT、限流、Principal
│   ├── tickets/        # 工单服务与状态机
│   ├── knowledge/      # 解析、分块、Embedding、BM25、RRF、Chroma
│   ├── agent/          # 工具循环、工具注册、PendingAction、会话
│   ├── audit/          # 审计写入
│   ├── models/         # SQLAlchemy 模型与枚举
│   ├── db/             # 会话、迁移辅助
│   └── core/           # 配置、日志、时间
├── frontend/
│   ├── app.py          # st.navigation 多页入口与登录门禁
│   ├── api_client.py   # 唯一 HTTP 数据入口
│   ├── views/          # AI 助手、我的工单、工单管理、知识库、管理员
│   └── components/     # 引用、工具事件、待确认卡片、工单卡片
├── tests/              # 309 个测试，含检索与端到端评估集
├── scripts/            # 迁移、种子、导入、评估、演示环境
├── alembic/            # 数据库迁移（0001–0004）
├── docs/               # 架构、安全、评估、演示指南与图
└── data/               # 本地数据库、Chroma、知识文件（Git 忽略）
```

---

## 已知限制

- **单机 SQLite**：适合演示与中小规模；并发写与多实例部署需要迁移到 PostgreSQL。
- **登录限流是进程内内存实现**：多进程/多实例部署会失效，生产需换 Redis 等共享存储。
- **本地模型推理**：BGE-small 在 CPU 上可用，但吞吐有限；大规模知识库需评估 GPU 或专用检索服务。
- **真实模型评估样本有限**：检索指标基于 56 条问题；Agent 回答质量只做了链路与小样本验证，未做大规模人工评分。
- **前端为 Streamlit**：适合内部工具与作品集演示，不适合需要精细交互与高并发的面向公众产品。
- **演示环境限制**：`.demo/` 是数据库与索引副本，演示期间产生的会话、工单、审计只写入副本；副本不会自动与正式库同步。
- **未接入生产基础设施**：没有 HTTPS 终止、对象存储、集中日志、告警与 CI/CD 配置。

---

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md) | 项目定位、用户与业务流程 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层架构、数据模型、关键决策 |
| [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) | 隔离演示环境、演示脚本与排障 |
| [docs/SECURITY_AND_LIMITATIONS.md](docs/SECURITY_AND_LIMITATIONS.md) | 威胁模型、控制措施与限制 |
| [docs/TEST_AND_EVALUATION.md](docs/TEST_AND_EVALUATION.md) | 测试策略、覆盖率与检索评估 |
| [docs/agent_architecture.md](docs/agent_architecture.md) | Agent 设计与工具循环细节 |
| [docs/retrieval_design.md](docs/retrieval_design.md) | 混合检索设计 |
| [docs/rbac_design.md](docs/rbac_design.md) | 角色与权限模型 |

---

*本项目为作品集 / 学习用途，示例企业与知识内容均为虚构。*
