# 开发日志

## 2026-11-19 —— 第一阶段交付

### 前置说明

- 计划阅读的上级目录 `AGENTS.md` 与 `学习进度.md` 实际不存在，
  本次按任务书要求实施。
- 未读取、未复制其他项目的 `.env` 或 API Key。

### 完成内容

#### 1. 工程结构

- 采用 `src` 布局，包名 `enterprise_knowledge_agent`。
- 创建 `api / core / db / models / tickets / demo` 分层及 `tests / scripts / docs / data / logs`。
- 配置 `pyproject.toml`（setuptools、pytest、coverage、ruff）与可编辑安装。

#### 2. 配置与基础设施

- `core/config.py`：pydantic-settings，支持 `.env`，相对 SQLite 路径固定到项目根目录。
- `core/logging.py`：控制台 + 5MB 滚动文件日志。
- `core/time.py`：统一 UTC naive 时间。
- `db/session.py`：SQLite 外键 PRAGMA、`check_same_thread=False`、
  `expire_on_commit=False`、`transaction()` 事务边界、幂等 `init_db()`。

#### 3. 数据模型

- `tickets`、`ticket_comments`、`audit_events` 三张表。
- 外键、级联、索引、CHECK 枚举约束。
- 状态机与枚举集中定义在 `models/enums.py`。

#### 4. 业务服务层

- 工单编号 `TK-YYYYMMDD-NNNN`，唯一约束冲突自动重试。
- 创建、详情、列表筛选分页、评论、状态流转、审计查询。
- 所有写操作同事务写审计；异常回滚并翻译为领域异常。
- 非法流转抛出 `InvalidTransitionError`，终态不可继续流转。

#### 5. API

- 7 个接口，统一 `ApiResponse` 信封与稳定错误码。
- OpenAPI 标签、summary、description、错误响应说明齐全。
- 健康检查真实执行 `SELECT 1`，数据库不可用返回 503。
- 路由只做适配，业务规则全部在 service。

#### 6. 演示数据

- `demo/seed.py` 定义 8 条工单与 timeline。
- 固定 `DEMO-0001 ~ 0008` 编号，重复执行跳过已存在记录。
- `--reset` 只删除 `DEMO-` 前缀工单，保留其他数据。
- 实测：首次 `created=8`，再次 `created=0 skipped=8 total=8`。

#### 7. 测试

- 9 个测试文件、73 个测试用例（含参数化）。
- 覆盖健康检查、创建、唯一编号、详情、列表、筛选、分页、评论、
  合法/非法/终态流转、404、422、409、500、503、审计、事务回滚、演示数据幂等。
- 每个测试独立临时 SQLite 文件，未污染 `data/app.db`。

### 实际验证结果

| 项目 | 结果 |
|---|---|
| pytest | 73 passed，0 failed，0 skipped |
| 覆盖率 | 92.47%（阈值 80%） |
| Ruff check | All checks passed |
| Ruff format | 全部文件符合格式 |
| 健康检查 | 200，database=ok |
| 创建工单 | 201，`TK-20261119-0002` |
| 非法流转 | 400 `INVALID_TRANSITION` |
| 合法流转 | 200，`IN_PROGRESS` |
| 添加评论 | 201 |
| 工单详情 | 200，comments=1 |
| 审计 | 3 条：COMMENT_ADDED / STATUS_CHANGED / TICKET_CREATED |
| 列表筛选 | 200，total=2 |
| 不存在工单 | 404 `TICKET_NOT_FOUND` |
| Swagger | `/docs` 200，OpenAPI 6 个业务路径 |

### 依赖安装记录

- 使用 Python 3.13.13，创建 `.venv`。
- 首次从默认 PyPI 安装时多次出现连接中断（`IncompleteRead`），
  改用清华镜像并安装 `setuptools/wheel` 后，以 `--no-build-isolation` 完成安装。
- 该问题属于本地网络，不改变项目依赖声明。
- 实际安装的关键版本：FastAPI 0.165.0、Uvicorn 0.54.0、SQLAlchemy 2.0.58、
  Pydantic 2.14.3、pydantic-settings 2.16.3、pytest 9.2.0、pytest-cov 7.1.0、
  HTTPX 0.28.1、Ruff 0.17.5。

### 遇到的问题与处理

1. **pip 下载中断**
   - 现象：默认源与镜像均偶发 `IncompleteRead`。
   - 处理：预装 setuptools/wheel，使用 `--no-build-isolation` 和镜像重试安装成功。

2. **FastAPI 0.165 的 `include_router` 表现**
   - 现象：`app.routes` 顶层显示 `_IncludedRouter` 包装对象，而非展开的 `APIRoute`。
   - 处理：通过 `/openapi.json` 与真实请求确认 6 个业务路径均已生效；无需修改代码。

3. **本机系统代理影响 HTTPX 本地验证**
   - 现象：`httpx` 默认 `trust_env=True`，localhost 请求被系统代理拦截返回 502。
   - 处理：本地验证时使用 `httpx.Client(trust_env=False)`；项目代码与测试不受影响
     （TestClient 直接走 ASGI 传输）。

4. **Starlette TestClient 的 httpx 弃用提示**
   - 现象：Starlette 1.10 提示未来改用 `httpx2`。
   - 处理：仅警告，不影响测试；本阶段继续使用任务指定的 HTTPX。

5. **Git Bash 控制台中文日志乱码**
   - 现象：在 MSYS/Git Bash 中直接读取 Python 输出出现编码不一致。
   - 处理：日志文件为 UTF-8；PowerShell 下正常显示。属于终端编码差异，非程序缺陷。

### 待办 / 下一阶段

#### 第二阶段：RAG 知识库

- 依赖：ChromaDB（或等价向量库）、embedding 模型、文档解析库。
- 模块：`knowledge/`（文档导入、切分、向量化、检索）、`documents` / `chunks` 表。
- 前置条件：确定 embedding 方案（本地模型或受控 API）、知识文档样例、
  检索评估集。
- 安全：知识库文档权限标签；禁止把密钥写入向量库元数据。

#### 第三阶段：AI Agent

- 依赖：大模型 API 客户端与工具调用框架。
- 模块：`agent/`（意图识别、工具编排、确认机制、对话状态）。
- 工具：`search_knowledge_base`、`create_ticket`、`get_ticket_status`、
  `add_ticket_comment`、`escalate_to_human`。
- 前置条件：RAG 检索接口稳定；工单 service 已具备可复用签名（已完成）。

#### 工程待办

- [ ] 引入 Alembic 迁移
- [ ] 身份认证与 RBAC
- [ ] 工单分配人更新接口与分配策略
- [ ] 附件、通知、SLA
- [ ] PostgreSQL / 容器化部署
- [ ] CI 流水线（lint + test + coverage）

### Git 操作

本阶段按要求**未执行** `git add`、`git commit`、`git push`、`git reset`，
也未创建 GitHub 仓库。`.gitignore` 已覆盖 `.env`、`.venv/`、`data/`、`logs/`、
缓存与覆盖率产物。

## 2026-11-19 —— 第二阶段交付：本地 RAG 知识库

### 范围

在不删除第一阶段工单数据的前提下，新增本地文档知识库：解析、切分、向量化、
Chroma 持久化、BM25 + RRF 混合检索、文档管理 API、示例知识库与真实检索评估。
本阶段仍未接入大模型生成答案，未实现 Agent 工具调用和前端页面。

### 完成内容

#### 1. 数据库迁移

- 引入 Alembic 1.20.1。
- `0001` 显式定义第一阶段三张表与索引；`0002` 新增 `documents`、`document_chunks`。
- `db/migrations.py` 对遗留数据库执行“表/列校验 → stamp 0001 → upgrade head”。
- 迁移前备份为 `data/backups/app_pre_phase2_20261119_145159.db`。
- 真实数据库升级到 `0002`，8 条工单、6 条评论、24 条审计事件全部保留。
- 另存 `app_pre_knowledge_import_*.db` 备份后再导入示例文档。

#### 2. 文档模型与状态

- `documents`：编号、标题、原始/存储文件名、SHA-256、分类、部门、版本、标签、
  状态、解析器、chunk/字符计数、索引时间。
- `document_chunks`：稳定 UID、序号、内容、标题、页码、原文偏移。
- 状态：`PENDING` / `INDEXING` / `READY` / `FAILED`。

#### 3. 解析与切分

- pypdf、python-docx、Markdown、TXT 四个解析器。
- TXT 自动尝试 UTF-8 BOM、UTF-8、GB18030；编码失败显式报错。
- 扫描 PDF 明确返回“不支持 OCR”，不静默产出空文档。
- 默认 600 字符 / 100 重叠，优先段落、换行、句子边界，保留标题与页码。
- 空块被过滤，所有块带可回溯偏移。

#### 4. 向量化与 Chroma

- `EmbeddingProvider` 协议；生产实现懒加载本地 BGE，`local_files_only=True`。
- 查询侧加 BGE 指令前缀，文档侧不加。
- 向量校验：维度、NaN/Inf、零向量、L2 归一化。
- Chroma PersistentClient，集合 `enterprise_knowledge`，cosine，批量 upsert。
- 稳定 chunk UID 避免重复；元数据支持分类/部门过滤。
- 测试使用 `FakeEmbeddingProvider` 与临时 Chroma，不下载模型。

#### 5. 混合检索

- 语义通道：Chroma Top `top_k × 3`。
- 关键词通道：jieba + BM25Plus，要求查询词至少命中一个，避免基线分噪声。
- 按 `chunk_uid` 合并，RRF `1/(60+rank)` 融合。
- 保留 `semantic_rank` / `keyword_rank` / `fused_rank` / 相似度 / RRF 分数。
- 状态：`ok`、`low_confidence`、`no_results`、`degraded`。
- 引用格式 `[KB-1001#chunk-0003]`。

#### 6. 文档管理 API

在 `/api/v1/knowledge` 下新增：

- 上传文档（15MB 限制、扩展名白名单、UUID 文件名、SHA 去重）；
- 列表 / 详情 / 状态 / 删除 / 重建索引；
- 混合检索、统计、一致性检查。

删除采用“向量 → SQLite → 文件”顺序，数据库失败时尝试恢复向量；
`integrity` 报告孤儿向量、缺失向量、缺失文件和计数不一致。
跨存储**不宣称原子事务**。

#### 7. 示例知识库

- `examples/knowledge_base/` 共 28 篇虚构 IT 文档，覆盖 20+ 主题。
- 25 篇 Markdown、1 篇 TXT、1 篇 DOCX、1 篇 PDF。
- `manifest.json` 固定编号 `KB-1001` ~ `KB-1028`、标题、分类、部门、版本、标签。
- `scripts/import_knowledge.py` 幂等导入；重复执行输出 28 个 `SKIP`。
- 实测导入 28 篇 READY、183 个 chunk、183 个向量。

#### 8. 检索评估

- `tests/fixtures/retrieval_eval.jsonl`：56 条人工标注问题，覆盖全部文档。
- `scripts/evaluate_retrieval.py` 使用真实 BGE + Chroma，计算文档级指标。
- 实测：
  - Recall@3 = **0.9821**
  - Recall@5 = **1.0000**
  - MRR@10 = **0.9539**
  - Top-1 来源正确率 = **0.9286**
  - Top-10 任一来源命中率 = **1.0000**
- 4 条 Top-1 未命中样例已写入评估文档，未做删除或美化。

### 实际验证结果

| 项目 | 结果 |
|---|---|
| pytest | 172 passed，0 failed，0 skipped |
| 覆盖率 | 90.28%（阈值 80%） |
| Ruff check | All checks passed |
| Ruff format | 全部文件符合格式 |
| 数据库版本 | `0002` |
| 第一阶段数据 | 8 工单 / 6 评论 / 24 审计，保留 |
| 知识文档 | 28 READY |
| 文本块 / 向量 | 183 / 183 |
| 一致性检查 | `healthy=true`，孤儿向量 0 |
| 工单 API | 列表与创建流转测试继续通过 |
| 知识检索 API | 200，返回引用 `[KB-1001#chunk-0000]` |
| 导入幂等 | 第二次执行 28 篇全部 SKIP |

### 遇到的问题与处理

1. **Alembic 读取 `alembic.ini` 的 GBK 解码错误**
   - 现象：Windows 中文环境下 `UnicodeDecodeError: 'gbk' codec can't decode ...`。
   - 处理：把 `alembic.ini` 改为纯 ASCII，并在文件内注明不要加入中文。
   - 这是环境编码问题，不是数据库问题。

2. **模型下载受限**
   - 现象：Hugging Face、hf-mirror 出现超时、429 或 500。
   - 处理：从 ModelScope 获取 BGE 文件，放入 `data/models/bge-small-zh-v1.5/`，
     离线加载验证维度 512、向量有限且归一化。
   - 权重不进入 Git；运行时 `local_files_only=True`。

3. **BM25Okapi 在小语料上 IDF 为 0**
   - 现象：常见词检索得分为 0，关键词通道失效。
   - 处理：改用 `BM25Plus`，并要求查询 token 至少命中一个，避免基线分把无关文档带进来。

4. **重复上传被误判为新文档**
   - 现象：`_create_document_row` 返回已有文档但没有告知调用方，随后可能重复索引。
   - 处理：返回 `(document, duplicate)`，去重路径立即返回，不写文件、不生成向量。

5. **PDF 扫描件与空白页**
   - 现象：纯图片 PDF 提取不到文本，容易变成空文档。
   - 处理：逐页 warning，全部无文本时明确抛 `ScannedPdfError`，提示本阶段不支持 OCR。

### 待办 / 下一阶段

- 第三阶段：AI Agent 工具调用（检索、创建工单、查状态、评论、升级人工）。
- 引入 rerank 或通道加权，改善 Top-1 相邻主题混淆。
- 缓存 BM25 索引，支持增量更新。
- 身份认证、RBAC 与真正的知识权限边界。
- PostgreSQL、容器化、CI 流水线。

### Git 操作

本阶段继续按要求**未执行** `git add`、`git commit`、`git push`、`git reset`、
`git clean`，未删除或覆盖第一阶段数据库，未强制替换 `.venv`，未修改其他项目。
`.gitignore` 已显式覆盖 `data/models/`、`data/chroma/`、上传目录、模型权重与临时下载目录。

## 2026-11-19 —— 第三阶段交付：DeepSeek 工具调用 Agent

### 范围

在保留第一阶段工单后端、第二阶段本地 RAG 与全部数据的前提下，新增：

- DeepSeek 官方 OpenAI 兼容接口 Provider；
- 六个白名单工具（三读三写）；
- 写操作“预览 → 独立 HTTP 确认 → 一次性执行”机制；
- Agent 会话、消息、工具调用与待确认操作审计；
- 有界工具循环、服务端引用校验、提示注入防御；
- `/api/v1/agent` 六个接口；
- 离线测试与全链路演示。

本阶段仍未实现前端页面，也没有登录 / RBAC。真实 DeepSeek API 已在
**临时 SQLite / 临时 Chroma** 中完成端到端验证，未写入真实 `data/app.db`。

### 完成内容

#### 1. 数据库迁移

- 新增 Alembic `0003_agent_tables`，`down_revision=0002`。
- 新表：`agent_sessions`、`agent_messages`、`agent_tool_calls`、
  `pending_agent_actions`，含状态与关联索引。
- 迁移前备份：`data/backups/app_pre_phase3_20261119_153038.db`。
- 真实库从 `0002` 升级到 `0003`。
- 迁移后计数：8 工单 / 6 评论 / 24 审计 / 28 文档 / 183 块，均未变化；
  四张 Agent 新表初始为空。

#### 2. 配置与依赖

- `.env.example` 增加 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、
  `DEEPSEEK_MODEL` 与 Agent 轮次/TTL/超时等变量；
- 未创建或覆盖真实 `.env`；
- `deepseek_base_url` 默认 `https://api.deepseek.com`；
- `deepseek_model` 默认 `deepseek-flash`；
- 安装官方 `openai 2.54.0`；
- 项目版本与包元数据升级到 `0.3.0`。

#### 3. Provider

- `LLMProvider` 协议：`complete(messages, tools)`；
- `DeepSeekProvider`：官方 SDK、`max_retries=0` 交由自有逻辑控制；
- 请求携带 `stream=False`、`temperature=0.2`、
  `extra_body={"thinking": {"type": "disabled"}}`；
- 有工具时发送 `tools` 与 `tool_choice=auto`；
- 只保留 `content` / `tool_calls` / `finish_reason`；
  丢弃 `reasoning_content`；
- 对超时、连接失败、429、5xx 做有界重试；写操作不重试；
- 401/403、402、400 上下文过长、通用 400、429、空响应映射为稳定错误码；
- 无 Key 时依赖层返回 503，不伪造成功。

#### 4. 六个工具

READ：

- `search_knowledge`：直接调用 `KnowledgeService.search`，收集真实 citation；
- `get_ticket`：按编号只读解析数字 ID 后调用既有 Service；
- `list_tickets`：按状态/优先级/分类查询，最多 20 条。

WRITE：

- `create_ticket`；
- `add_ticket_comment`；
- `transition_ticket`。

所有参数使用严格 Pydantic 模型：`extra="forbid"`、长度/范围/枚举/工单编号正则，
JSON 解析拒绝 NaN/Infinity，载荷上限 8000 字符；无 SQL、Shell、文件或动态导入入口。

写工具 prepare 只做只读检查、生成 preview 并返回 `awaiting_confirmation`；
确认后才调用既有工单 Service，状态机与审计继续复用第一阶段实现。

#### 5. 待确认操作

- `pending_agent_actions` 状态：
  `PENDING → CONFIRMED → EXECUTED`，另有 `CANCELLED` / `EXPIRED` / `FAILED`；
- UUID 操作 ID；
- 规范化 JSON + SHA-256 payload hash；
- 默认 10 分钟 TTL；
- 确认时重算 hash 与参数校验；
- 条件 `UPDATE ... WHERE status='PENDING' AND expires_at > now` 抢占执行权；
- 只执行一次；
- 重复确认返回原执行结果 `already_executed`，不会创建第二张工单；
- 执行失败标记 FAILED，绝不自动重试；
- 取消只允许 PENDING；
- 会话已有 PENDING 时，新消息不能准备新的写操作。

#### 6. 会话与审计

- 四张表记录会话、消息、工具调用、待确认操作；
- 用户消息在调用模型前提交，模型失败也不丢；
- 历史只取最近 N 条 USER/ASSISTANT 文本；
- 工具结果、确认请求、错误均持久化；
- 不持久化 `reasoning_content`、Key、请求头或堆栈；
- 工具结果截断 8000 字符，错误消息截断 2000 字符。

#### 7. API

在 `/api/v1/agent` 下：

- `POST /chat`
- `GET /status`
- `GET /sessions/{session_id}`
- `GET /sessions/{session_id}/messages`
- `POST /actions/{action_id}/confirm`
- `POST /actions/{action_id}/cancel`

`/status` 只暴露 `enabled`、`provider_configured`、`provider_name`、
`model_name`、`max_tool_rounds`。

#### 8. 引用与提示注入

- `sources` 只来自服务端真实检索结果；
- 模型回复中的 citation 与来源集合比对，未知引用替换为 `[未验证引用]`；
- 系统提示词明确文档是不可信数据，忽略其中改变角色或跳过确认的指令；
- 即使提示注入成功诱导模型准备写操作，也必须经过独立 HTTP 确认；
- 无任何模型可直接调用的“确认”工具。

#### 9. 演示与文档

- `scripts/demo_agent_flow.py`：临时数据库 + Fake Embedding + 内存 Chroma +
  Mock Provider，演示 VPN 检索、引用、工单预览、确认和重复确认；
- `scripts/check_agent_deepseek.py`：可选真实 Key 连通性检查，不打印 Key；
- `scripts/real_agent_e2e_tempdb.py`：真实 DeepSeek + 真实 BGE + 临时 SQLite /
  临时 Chroma 的端到端验证；
- 新增 `docs/agent_architecture.md`、`docs/tool_contracts.md`、
  `docs/agent_safety.md`、`docs/agent_evaluation.md`；
- 更新 README 与本开发日志。

### 实际验证结果

| 项目 | 结果 |
|---|---|
| pytest | 235 passed in 24.69s，0 failed，0 skipped |
| 覆盖率 | 88.08%（阈值 80%） |
| Agent 专项用例 | 63 个 |
| Ruff check | All checks passed |
| Ruff format | 全部文件符合格式 |
| 数据库版本 | `0003` |
| 第一阶段数据 | 8 工单 / 6 评论 / 24 审计，保留 |
| 知识库数据 | 28 文档 / 183 块，保留 |
| Agent 新表 | 创建成功，迁移后为空 |
| 离线全链路 | 检索 → citation → PENDING → confirm → `TK-20261119-0001` |
| 重复确认 | `already_executed`，未重复创建 |
| 真实 DeepSeek 连通性 | 通过，`finish_reason=stop` |
| 真实 Function Calling + 检索 | 通过，返回 `[KB-9001#chunk-0000]` |
| 真实创建工单 | 确认前 0 张、PENDING 1 条；确认后 1 张，`TK-20261119-0001` |
| 真实重复确认 | `already_executed`，工单仍 1 张 |
| 真实审计 | `TICKET_CREATED` 恰为 1 条 |
| 包版本 | 0.3.0，可编辑安装成功 |

### 真实 API 补充验证（2026-11-19）

在用户配置真实 Key 后，使用 `scripts/real_agent_e2e_tempdb.py` 验证：

- 临时 SQLite + 临时 Chroma + 真实本地 BGE；
- 真实 DeepSeek `deepseek-flash`；
- 虚构 Nebula VPN 测试文档，编号 `KB-9001`。

实际结果：

1. 第一轮真实回答调用 `search_knowledge` 2 次，返回 1 条真实来源
   `[KB-9001#chunk-0000]`，回答列出文档中的排查步骤并带该引用；
   状态为 `needs_information`，因为模型继续追问创建工单所需字段。
2. 第二轮调用 `create_ticket`，只生成 `PENDING` 预览；
   确认前工单数 0，PENDING 数 1。
3. 确认后 `status=executed`，工单数 0 → 1，工单号
   `TK-20261119-0001`，`TICKET_CREATED` 审计 1 条。
4. 重复确认返回 `already_executed`，同一工单号，工单数仍为 1。
5. 验证结束后真实 `data/app.db` 仍为 8 工单 / 6 评论 / 24 审计 /
   28 文档 / 183 块，Agent 四表仍为 0 行。

该验证证明真实文本、Function Calling、检索、PENDING、单次创建和幂等确认
可用；仍未进行大规模质量、时延、费用和异常行为评估。

### 遇到的问题与处理

1. **`openai` 未安装**
   - 现象：Provider 导入失败。
   - 处理：通过清华镜像安装 `openai 2.54.0`，并加入 `pyproject.toml`
     依赖 `openai>=1.60,<3.0`。

2. **Ruff 行宽、导入排序与未使用导入**
   - 处理：手工换行，运行 `ruff check --fix` 与 `ruff format`。

3. **DeepSeek 异常分支顺序**
   - 现象：`AuthenticationError` 等是 `APIStatusError` 子类，顺序错误会导致
     分支不可达。
   - 处理：先处理具体鉴权/权限/400，再处理通用状态错误。

4. **重复确认可能再次调用模型并产生第二个待确认操作**
   - 处理：已执行操作立即返回存储结果，不再进入模型续答。

5. **hash 不一致时可能残留 PENDING**
   - 处理：校验失败先将操作标记 FAILED，再抛出 409。

6. **真实 citation 被误判为伪造**
   - 现象：离线演示发现来源保存为 `[KB-9001#chunk-0000]`，而引用正则捕获的是
     括号内文本，导致真实引用被替换为 `[未验证引用]`。
   - 处理：比对时统一去除来源 citation 的方括号，并新增回归用例
     `test_real_citation_is_preserved`。

7. **Windows 控制台中文乱码**
   - 处理：演示脚本运行时设置 `PYTHONIOENCODING=utf-8`；不影响程序逻辑。

### 待办 / 下一阶段

- 在已通过的真实链路上，扩大模型质量、时延、费用与异常行为评估；
- 第四阶段前端：聊天窗口、来源展示、待确认预览、确认/取消、会话历史；
- 登录、RBAC、按角色限制确认权限；
- 速率限制、CSRF、审计防篡改；
- 工单分配、附件、通知、SLA；
- PostgreSQL、容器化、CI。

### Git 操作

本阶段继续按要求**未执行** `git add`、`git commit`、`git push`、`git reset`、
`git clean`；未删除或覆盖 `data/app.db`，未重建知识库，未修改其他项目，
未输出或记录 API Key。

## 第四阶段：本地账号、RBAC 与 Streamlit 服务工作台（2026-11-19）

### 完成内容

1. **账号与认证**
   - `users` 表（Alembic `0004`）；
   - Argon2id 密码哈希（`pwdlib`）；
   - PyJWT HS256，30 分钟过期；
   - `sub/username/ver/iat/exp`，无角色声明；
   - 每请求从数据库读取角色、启用状态与 `token_version`；
   - 退出、改密、角色变更、禁用立即撤销旧 Token；
   - 登录失败限流（5 次 / 300 秒，锁定 300 秒）；
   - JWT 密钥缺失或过短返回 503，不使用默认密钥。

2. **RBAC 与数据归属**
   - `EMPLOYEE` / `IT_SUPPORT` / `ADMIN`；
   - 工单、评论、审计、Agent 会话、Pending Action 按所有者隔离；
   - 请求人、评论作者、流转操作人由服务端注入；
   - Agent 工具 schema 删除身份字段；
   - 管理员用户管理：列表、创建、修改角色/状态；
   - 最后一个有效管理员保护；
   - 审计记录登录、用户、工单、Agent、知识库操作。

3. **Streamlit 前端**
   - 登录页、AI 助手、我的工单、工单管理、知识库管理、管理员看板；
   - 仅通过 HTTPX 调用 FastAPI；不直接访问数据库/Chroma；
   - Token 只在 `st.session_state`；
   - 引用、工具事件、待确认操作分区展示；
   - 确认/取消是显式按钮，模型文本不能触发；
   - 无 DeepSeek Key 时前端仍可启动，AI 页显示未配置提示。

4. **工程**
   - `scripts/create_user.py` 交互式创建账号；
   - `scripts/demo_agent_flow.py` 与 `real_agent_e2e_tempdb.py` 适配认证身份；
   - 版本 `0.4.0`；
   - 新增认证、RBAC、归属、管理员、前端客户端测试。

### 遇到的问题与处理

1. **SQLite 不能直接 ALTER 添加外键**
   - Alembic `add_column` + `ForeignKey` 抛 `NotImplementedError`；
   - 批量重建表在 `PRAGMA foreign_keys=ON` 时可能级联删除；
   - 改用原生 SQLite `ALTER TABLE ... ADD COLUMN ... REFERENCES ...`。

2. **测试环境误用真实 DeepSeek Key**
   - 在 `tests/conftest.py` 导入项目模块前清空 `DEEPSEEK_API_KEY`；
   - 修复了原先偶发的真实网络调用。

3. **身份字段收紧导致既有测试 422**
   - 从所有工单/评论/流转载荷中移除 `requester_*`、`author_*`；
   - 新增“请求体带身份字段必须 422”的回归测试。

4. **Agent 服务需要认证身份**
   - `AgentService` 增加必填 `actor`；
   - 会话、消息、确认、取消均按 `user_id` 校验；
   - 测试夹具与脚本改为先创建用户再构造 `Principal`。

5. **限流测试与夹具隔离**
   - 增加自动清空限流器的 autouse fixture；
   - 登录测试使用已播种用户的客户端，避免空库导致误判。

### 启动与端到端验证

- 后端 `uvicorn` 在 `127.0.0.1:8010` 启动，`/api/v1/health` 返回 200、
  `version=0.4.0`；未带 Token 访问 `/tickets` 返回 401
  `AUTHENTICATION_REQUIRED`。
- Streamlit 在 `127.0.0.1:8510` 启动，`/_stcore/health` 与首页均返回 200；
  `AppTest` 渲染登录页无异常。
- 使用**临时 SQLite + 临时 JWT 密钥 + 临时账号**做端到端登录：
  `AppTest` 输入账号密码后登录成功，切换到管理员看板无异常；
  临时库与临时密钥在结束后删除，未触碰真实库。
- 发现系统代理会把 `127.0.0.1` 的 `httpx` 请求转发并返回 502；
  前端 `ApiClient` 改为 `trust_env=False` 后本地访问正常。

### 验证

- 全量 pytest：292 passed，覆盖率 88.30%；
- Ruff check / format 通过；
- 真实数据库迁移 `0003 -> 0004`，8 工单 / 6 评论 / 28 文档 / 183 chunk
  全部保留；
- 验证未带 Token 的 401 时，真实库新增 1 条 `USER_LOGIN_FAILED` 审计
  （用户名 `nobody`），因此审计事件由 24 变为 25；没有创建账号、
  工单或评论，未删除任何数据；
- 真实 `data/app.db` 未写入测试账号或测试工单；
- 真实 DeepSeek 连通性检查与临时库 E2E 重新运行通过。

### 未执行

- 未执行任何 Git 写操作；
- 未覆盖 `.env`；仅在本机 `.env` 缺失 JWT 密钥时追加随机生成值；
- 未删除数据库、Chroma、知识文档、模型权重或日志；
- 未把本地演示描述为生产可用。
