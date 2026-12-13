# 测试与评估

> 本文记录项目的测试策略、最近一次实测结果、检索评估口径，以及哪些内容尚未覆盖。
> 所有数字均来自本机实际执行，不使用估算值。

> **当前基线：2026-12-13。** 2026-11-19 的数据保留在对应章节并标注为「历史基线」，仅用于追溯，不代表当前状态。

## 0. 最新实测结果速览（2026-12-13）

| 项目 | 最新结果 |
|---|---|
| 自动化测试 | **309 passed**，0 failed，0 skipped（39.38s） |
| 覆盖率 | **88.59%**（语句与分支，阈值 80%） |
| Ruff | check 通过；format 153 files already formatted |
| 检索评估（56 题） | Recall@3 **98.21%**；Recall@5 **100%**；MRR@10 **0.9539**；Top-1 **92.86%** |
| 检索延迟（56 题） | P50 **84.83 ms**；P95 **111.48 ms**；平均 **239.13 ms** |
| 端到端基线（20 题） | **20/20 通过（100%）**；详见 [agent_e2e_eval_report.md](agent_e2e_eval_report.md) |

原始报告：[retrieval_report.json](../data/eval/retrieval_report.json)、
[agent_e2e_report.json](../data/eval/agent_e2e_report.json)。

## 1. 测试策略

| 层级 | 方式 | 说明 |
|---|---|---|
| 单元测试 | pytest | 分块、解析、RRF、状态机、工具参数校验、密码与 JWT |
| 服务/API 测试 | FastAPI `TestClient` + 临时 SQLite | 认证、RBAC、归属、工单、知识库、Agent |
| 前端客户端测试 | `httpx.MockTransport` | 不启动真实后端 |
| 检索评估 | 真实 BGE + 真实 Chroma | 56 条标注问题，文档级指标 |
| Agent 链路 | Mock Provider / 真实 DeepSeek + 临时库 | 工具循环、PENDING、确认与幂等 |
| 界面验证 | 真实服务 + 无头 Chrome CDP | 截图人工核验，非自动化 E2E |

### 测试替身

普通 `pytest` 使用：

- `FakeEmbeddingProvider`：确定性向量，不下载模型；
- 临时 Chroma 目录：不读写 `data/chroma`；
- `MockLLMProvider`：不访问 DeepSeek；
- 临时 SQLite 与临时 JWT Secret：不读写 `data/app.db`。

因此 **CI 或本地测试不需要网络、API Key 或模型权重**。

## 2. 自动化测试实测

### 2.1 2026-12-13 最新实测结果

执行时间：2026-12-13。

```powershell
python -m pytest
```

结果：

```text
309 passed in 39.38s

Required test coverage of 80% reached. Total coverage: 88.59%
```

| 项目 | 结果 |
|---|---|
| 通过 | 309 |
| 失败 | 0 |
| 跳过 | 0 |
| 总覆盖率 | 88.59% |
| 阈值 | 80%（`--cov-fail-under=80`） |
| 耗时 | 39.38s |

覆盖率配置见 [pyproject.toml](../pyproject.toml)：`branch = true`，
只统计 `enterprise_knowledge_agent` 包。

### 2.2 2026-11-19 历史基线（保留）

> 以下为 2026-11-19 的历史执行记录，仅用于追溯；当前基线见 2.1。

执行时间：2026-11-19。

```powershell
python -m pytest
```

结果：

```text
292 passed in 42.13s

TOTAL   4153 statements   391 missed   658 branches   128 partial   88.30%
Required test coverage of 80% reached. Total coverage: 88.30%
```

| 项目 | 结果 |
|---|---|
| 通过 | 292 |
| 失败 | 0 |
| 跳过 | 0 |
| 语句覆盖 | 4153 条中命中 3762 条 |
| 分支覆盖 | 658 个分支中 128 个部分覆盖 |
| 总覆盖率 | 88.30% |
| 阈值 | 80%（`--cov-fail-under=80`） |

### 测试文件分布

```text
tests/
├── test_auth.py              # 登录、JWT、登出、改密、限流
├── test_rbac.py              # 角色权限
├── test_ownership.py         # 资源归属隔离
├── test_admin.py             # 用户管理、统计、最后管理员保护
├── test_tickets_create.py    # 创建与校验
├── test_tickets_query.py     # 查询、分页、过滤
├── test_transitions.py       # 状态机
├── test_comments.py          # 评论
├── test_audit.py             # 审计
├── test_knowledge_api.py     # 知识库接口
├── test_knowledge_service.py # 入库、索引、一致性
├── test_chunking.py          # 分块
├── test_parsing.py           # TXT/MD/DOCX/PDF 解析
├── test_embedding.py         # 向量提供者
├── test_keyword_index.py     # BM25
├── test_retrieval.py         # 混合检索与 RRF
├── test_vector_store.py      # Chroma 封装
├── test_agent_service.py     # Agent 循环与确认
├── test_agent_tools.py       # 工具参数与执行
├── test_agent_provider.py    # DeepSeek 映射、重试、工具解析
├── test_frontend_api_client.py
├── test_migrations.py
├── test_health.py
├── test_seed.py
└── test_transactions.py
```

## 3. 静态检查

```powershell
ruff check src tests scripts frontend alembic
ruff format --check src tests scripts frontend alembic
```

实测（2026-12-13）：

```text
All checks passed!
153 files already formatted
```

Ruff 规则：`E`、`F`、`I`、`UP`、`B`、`C4`、`SIM`、`RUF`，行宽 100。

## 4. 检索评估

### 4.1 数据集与口径

| 项目 | 值 |
|---|---|
| 数据集 | `tests/fixtures/retrieval_eval.jsonl` |
| 版本 | 1.0.0 |
| SHA-256 | `7cee683b…a06ad` |
| 问题数 | 56 |
| 知识库 | 28 篇文档 / 183 个文本块 |
| 评估层级 | 文档级（同一文档的多个块只计一次） |
| 检索模式 | 语义 + BM25 + RRF |
| 参数 | top_k=10、candidate_multiplier=3、rrf_k=60、min_similarity=0.30 |

### 4.2 实测指标

#### 2026-12-13 最新结果

报告生成时间：2026-12-13T08:04:31.068999+00:00，文件：
[retrieval_report.json](../data/eval/retrieval_report.json)。

| 指标 | 结果 |
|---|---|
| Recall@3 | 0.9821 |
| Recall@5 | 1.0000 |
| MRR@10 | 0.9539 |
| Top-1 来源正确率 | 0.9286（52/56） |
| Top-10 任一命中率 | 1.0000 |
| 状态 | 56/56 查询成功 |

延迟（毫秒）：

| 指标 | 值 |
|---|---|
| 平均 | 239.13 |
| P50 | 84.83 |
| P95 | 111.48 |
| 最大 | 8452.04 |

> 最大值约 8.45 秒，包含首次查询的模型加载/预热成本，不代表稳定检索延迟。
> 报告中保留了逐条查询的排名与命中文档，可用于分析失败样例。

#### 2026-11-19 历史基线（保留）

> 以下为 2026-11-19 的历史结果，仅用于追溯；当前基线见上。

报告生成时间：2026-11-19T07:03:51Z，文件：
`data/eval/retrieval_report.json`。

| 指标 | 结果 |
|---|---|
| Recall@3 | 0.9821 |
| Recall@5 | 1.0000 |
| MRR@10 | 0.9539 |
| Top-1 来源正确率 | 0.9286（52/56） |
| Top-10 任一命中率 | 1.0000 |
| 状态 | 56/56 查询成功 |

延迟（毫秒）：

| 指标 | 值 |
|---|---|
| 平均 | 252.47 |
| P50 | 94.54 |
| P95 | 99.70 |
| 最大 | 8947.17 |

> 最大值包含首次查询的模型加载/预热成本，不代表稳定检索延迟。
> 报告中保留了逐条查询的排名与命中文档，可用于分析失败样例。

### 4.3 复现

```powershell
# 需要：本地 BGE 模型、已导入示例知识库、可用的 data/chroma
python scripts/evaluate_retrieval.py
```

脚本会重新生成 `data/eval/retrieval_report.json`。该评估只读知识库，
不调用 DeepSeek。

## 5. Agent 链路验证

### 5.1 离线全链路（Mock Provider）

```powershell
python scripts/demo_agent_flow.py
```

在临时 SQLite 中验证：

1. 文档入库并检索到 `[KB-9001#chunk-0000]`；
2. 模型回答后返回 sources；
3. `create_ticket` 生成 PENDING，确认前工单数为 0；
4. 确认后工单数 0 → 1，工单号 `TK-20261119-0001`；
5. 重复确认返回 `already_executed`，工单数仍为 1。

该演示证明工具链与确认机制可用，不代表真实模型回答质量。

### 5.2 真实 DeepSeek + 临时库

```powershell
python scripts/real_agent_e2e_tempdb.py
```

使用真实 DeepSeek、真实 BGE、临时 SQLite/Chroma，验证真实 Function Calling、
引用回答、确认前无写入、确认后建单、重复确认幂等，以及恰好一条
`TICKET_CREATED` 审计。

> 该脚本不会写入 `data/app.db`。历史执行记录见
> [README 的“真实 DeepSeek 临时库验证”](../README.md#agent-链路验证)。

### 5.3 界面实测

Phase 5 的 7 张截图来自真实运行环境：

- 后端：FastAPI + 隔离演示库；
- 模型：真实 DeepSeek；
- 前端：Streamlit；
- 截图方式：无头 Chrome + CDP，未安装 Playwright。

界面中可见：

- 带 `[KB-1001#chunk-0001]` 引用的回答；
- 展开的“知识来源 · 7 条”；
- `search_knowledge` 工具事件；
- “待确认写操作 · 创建工单”卡片与“确认执行 / 取消操作”按钮。

截图用于展示，不作为自动化断言；界面回归仍依赖人工与基础组件测试。

### 5.4 2026-12-13 端到端基线（20/20）

| 项目 | 结果 |
|---|---|
| 用例数 | 20 |
| 通过 / 失败 | 20 / 0 |
| 通过率 | 100% |
| 知识库问答 | 8/8 |
| 超纲拒答 | 4/4 |
| 工单安全与幂等 | 5/5 |
| 防幻觉与边界 | 3/3 |
| 总耗时 | 35,716.40 ms |
| 平均单题耗时 | 1,785.82 ms |

逐题明细、Token 与成本见 [agent_e2e_eval_report.md](agent_e2e_eval_report.md)；
原始数据见 [agent_e2e_report.json](../data/eval/agent_e2e_report.json)。

## 6. 未覆盖与不在自动化范围的内容

| 内容 | 原因 |
|---|---|
| 浏览器端 E2E 自动化 | 未安装 Playwright，截图脚本为一次性 CDP 工具 |
| 真实 DeepSeek 大规模质量评估 | 成本与样本限制；仅做链路与小样本验证 |
| 真实网络故障注入 | 供应商错误映射由单元测试覆盖，未做线上混沌测试 |
| 多实例并发与压测 | SQLite 定位为单机，未做生产级压测 |
| 前端视觉回归 | 无设计基线截图对比 |
| 安全渗透测试 | 仅做代码级威胁建模与自动化用例 |

## 7. 如何判断一次改动是安全的

建议的最小门禁：

```powershell
ruff check src tests scripts frontend alembic
ruff format --check src tests scripts frontend alembic
python -m pytest
```

涉及以下区域时，额外人工检查：

- `auth/`：Token 撤销、角色读取、限流；
- `agent/actions.py`：哈希、TTL、条件更新、幂等；
- `tickets/service.py`：状态机与归属；
- `knowledge/service.py`：路径解析与一致性；
- `frontend/`：是否把 HTML 当 Markdown 渲染、是否泄露 Token。
