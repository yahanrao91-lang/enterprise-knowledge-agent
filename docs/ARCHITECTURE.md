# 系统架构

> 面向需要维护或扩展本项目的工程师。重点说明分层边界、请求链路、数据模型与关键设计决策。
> 产品视角见 [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md)。

## 1. 总体结构

系统由三个可独立启动的部分组成：

```text
浏览器
  │
  ▼
Streamlit 工作台（frontend/）        ← 只通过 HTTPX 调用后端
  │  HTTP + Bearer JWT
  ▼
FastAPI 应用（src/.../api/）          ← 鉴权、校验、路由
  │
  ▼
领域服务（tickets / knowledge / agent / auth / audit）
  │
  ├── SQLite（SQLAlchemy 2.0）
  ├── Chroma（本地向量库）
  ├── BGE-small-zh-v1.5（本地推理）
  └── DeepSeek API（仅 Agent 对话）
```

图表源文件：

- [diagrams/system_architecture.mmd](diagrams/system_architecture.mmd)
- [diagrams/agent_workflow.mmd](diagrams/agent_workflow.mmd)
- [diagrams/rag_pipeline.mmd](diagrams/rag_pipeline.mmd)

### 分层职责

| 层 | 位置 | 职责 | 禁止事项 |
|---|---|---|---|
| 前端 | `frontend/` | 页面、会话状态、HTTP 调用 | 不导入 SQLAlchemy / Chroma / 模型 |
| API | `api/routes/` | 鉴权依赖、参数校验、响应封装 | 不写复杂业务逻辑 |
| 服务 | `tickets/`、`knowledge/`、`agent/`、`auth/` | 业务规则、事务、权限 | 不感知 HTTP 细节 |
| 模型 | `models/` | 表结构、枚举、关系 | 不含业务判断 |
| 基础设施 | `db/`、`core/` | 会话、迁移、配置、日志 | — |

前端只持有 JWT 与用户信息；不接触数据库、向量库或模型密钥。

## 2. 请求生命周期

以 `POST /api/v1/agent/chat` 为例：

```text
1. CORS / 请求 ID 中间件
2. get_current_user：解析 JWT → 查库校验 is_active / token_version → Principal
3. Pydantic 校验 AgentChatRequest
4. get_agent_service：注入 DB Session、KnowledgeService、LLM Provider
5. AgentService.chat：
   a. 载入或创建会话（按 user_id 隔离）
   b. 保存用户消息
   c. 组装系统提示 + 历史 + 工具定义
   d. 进入有界工具循环（≤5 轮、≤5 次调用）
   e. 只读工具立即执行；写工具生成 PENDING
   f. 保存助手消息、工具事件
6. 记录 AGENT_CHAT 审计
7. 统一响应 { success, data, meta, error }
```

异常由领域异常映射为稳定错误码与 HTTP 状态，例如：

| 场景 | HTTP | 错误码 |
|---|---|---|
| 未登录 / Token 失效 | 401 | `AUTHENTICATION_REQUIRED` |
| 角色不足 / 非本人资源 | 403 / 404 | `FORBIDDEN` / `NOT_FOUND` |
| 非法状态流转 | 409 | `INVALID_TRANSITION` |
| 待确认操作过期 | 409 | `PENDING_ACTION_EXPIRED` |
| 预览哈希不一致 | 409 | `PENDING_ACTION_HASH_MISMATCH` |
| 模型未配置 | 503 | `AGENT_NOT_CONFIGURED` |
| 模型连接失败 | 502 | `AGENT_PROVIDER_ERROR` |

响应格式统一为：

```json
{
  "success": true,
  "data": {},
  "meta": null,
  "error": null
}
```

## 3. 数据模型

共 10 张业务表 + `alembic_version`：

| 表 | 说明 | 关键字段 |
|---|---|---|
| `users` | 本地账号 | `username`、`role`、`password_hash`、`token_version` |
| `tickets` | 工单 | `ticket_no`、`status`、`priority`、`created_by_user_id` |
| `ticket_comments` | 评论 | `ticket_id`、`author_type`、`content` |
| `audit_events` | 审计 | `action`、`actor_type`、`actor_user_id`、`details_json` |
| `documents` | 文档元数据 | `document_code`、`content_sha256`、`status`、`chunk_count` |
| `document_chunks` | 文本块 | `chunk_uid`、`content`、`heading`、`chunk_index` |
| `agent_sessions` | 会话 | UUID 主键、`user_id`、`status` |
| `agent_messages` | 消息 | `role`、`kind`、`content` |
| `agent_tool_calls` | 工具调用审计 | `tool_name`、`is_write`、`status`、`pending_action_id` |
| `pending_agent_actions` | 待确认写操作 | `payload_hash`、`preview_json`、`expires_at`、`status` |

关系要点：

- `tickets.created_by_user_id`、`agent_sessions.user_id`、`audit_events.actor_user_id`
  均可空，兼容第四阶段之前的历史数据。
- `document_chunks.chunk_uid` 是检索与引用的稳定标识，格式如 `doc-1-chunk-0004`。
- `pending_agent_actions.payload_hash` 是规范化 JSON 的 SHA-256，确认时重新比对。

迁移使用 Alembic，当前版本 `0004`。应用启动时会执行安全的数据库升级；
迁移文件位于 `alembic/versions/`。

## 4. 工单状态机

```text
NEW ──────────► IN_PROGRESS ──► WAITING_USER ──► IN_PROGRESS
 │                   │                │
 │                   ├──────────────► RESOLVED ──► CLOSED
 │                   │                    │
 ▼                   ▼                    └──────► IN_PROGRESS
CANCELLED          CANCELLED
```

规则：

- `CLOSED` / `CANCELLED` 为终态，不再允许流转；
- 流转目标不在允许集合内时返回 409，不写入任何数据；
- 状态校验在服务层执行，API 与 Agent 工具共用同一套规则。

## 5. Agent 设计

### 5.1 工具白名单

`agent/tools` 注册固定六个工具，未知名称直接拒绝：

| 工具 | 类型 | 说明 |
|---|---|---|
| `search_knowledge` | READ | 混合检索，返回引用片段 |
| `get_ticket` | READ | 按工单号查询 |
| `list_tickets` | READ | 条件列表 |
| `create_ticket` | WRITE | 生成 PENDING 预览 |
| `add_ticket_comment` | WRITE | 生成 PENDING 预览 |
| `transition_ticket` | WRITE | 生成 PENDING 预览 |

工具参数经过 JSON Schema 校验：拒绝未知字段、超长字符串、NaN、错误类型；
校验失败以工具错误结果回填给模型，不产生副作用。

### 5.2 写操作两阶段

```text
模型调用 write tool
  → 只读校验（工单是否存在、状态是否允许）
  → 规范化 payload + SHA-256
  → 写入 pending_agent_actions（PENDING，10 分钟 TTL）
  → 返回预览给前端

用户点击“确认执行”
  → POST /agent/actions/{id}/confirm
  → 校验：归属、状态、TTL、payload_hash
  → 条件更新 PENDING → EXECUTING（防止并发重复）
  → 调用工单服务落库
  → 标记 EXECUTED / FAILED
```

重复确认（`EXECUTED`）返回幂等结果；过期、已取消、哈希不匹配均拒绝。

### 5.3 有界循环

- 最多 `AGENT_MAX_TOOL_ROUNDS=5` 轮模型调用；
- 最多 `AGENT_MAX_TOOL_CALLS=5` 次工具调用；
- 历史消息最多 12 条，避免上下文无限增长；
- 模型请求超时 45 秒，无副作用请求最多重试 2 次。

## 6. RAG 设计

### 6.1 入库

```text
上传 → 扩展名/大小校验 → 保存原文件
     → 解析（TXT/MD/DOCX/PDF）
     → 分块（600 字，重叠 100，优先按标题）
     → BGE 向量化（512 维，CPU）
     → Chroma upsert
     → SQLite 写入 documents / document_chunks
```

以 `content_sha256` 去重；重复文件不重复索引。索引失败会记录
`FAILED` 与公开的错误信息，不写入半成品向量。

### 6.2 检索

```text
query
 ├─ BGE 查询向量（带指令前缀）→ Chroma cosine 召回 top_k × 3
 └─ jieba 分词 → BM25Plus 召回
        ↓
     RRF 融合（k = 60）
        ↓
     相似度阈值 0.30、分类/部门过滤
        ↓
     Top-K（默认 5）
        ↓
     生成 [document_code#chunk_index] 引用
```

引用由系统根据命中的 `document_chunks` 生成，不依赖模型自行编造。

## 7. 认证与权限

- 密码：Argon2id（`pwdlib`），哈希不返回给前端；
- Token：JWT HS256，30 分钟，载荷包含 `sub`、`username`、`ver`；
- 每次请求从数据库读取用户角色与状态，不信任 Token 中的角色声明；
- 登出 / 改密 / 改角色 / 禁用会递增 `token_version`，旧 Token 立即失效；
- 归属规则：
  - `EMPLOYEE` 只能读取与操作自己的工单和 Agent 会话；
  - `IT_SUPPORT` 可处理全部工单；
  - `ADMIN` 可管理用户与查看全量审计；
- 最后一个管理员不能被降级或禁用。

## 8. 前端结构

| 页面 | 文件 | 说明 |
|---|---|---|
| 登录 / 改密 | `frontend/auth.py` | 登录门禁，JWT 仅保存在 `st.session_state` |
| AI 助手 | `frontend/views/assistant.py` | 对话、引用、工具事件、待确认卡片 |
| 我的工单 | `frontend/views/my_tickets.py` | 员工自己的工单 |
| 工单管理 | `frontend/views/ticket_management.py` | 支持人员处理工单 |
| 知识库管理 | `frontend/views/knowledge_management.py` | 上传、列表、检索预览、一致性 |
| 管理员看板 | `frontend/views/admin_dashboard.py` | 统计、用户、审计 |

`frontend/app.py` 使用 `st.navigation` 按角色注册页面；
`frontend/api_client.py` 是唯一 HTTP 入口，设置 `trust_env=False`，
避免系统代理把 `127.0.0.1` 请求转发出去。

## 9. 关键设计决策

| 决策 | 原因 | 取舍 |
|---|---|---|
| 写操作两阶段确认 | 模型不可能可靠地“理解授权” | 多一次交互，但副作用可控 |
| 引用由检索结果生成 | 防止模型编造来源 | 回答样式受检索质量约束 |
| 服务端强制 RBAC | 前端菜单可被绕过 | 需要在每个接口显式声明依赖 |
| SQLite | 零运维、便于复现 | 并发写入与多实例能力有限 |
| 本地 Embedding | 知识不出内网、测试可离线 | CPU 推理吞吐有限 |
| PENDING 存库 + 哈希 | 支持跨请求确认、防篡改 | 需要清理过期记录（当前按需处理） |

## 10. 扩展点

- 新增工具：在工具注册表增加 schema 与执行函数，写工具接入 PENDING；
- 新增文档格式：实现 parser 接口并注册；
- 换向量库：实现 `vector_store` 抽象，保持 `chunk_uid` 语义；
- 换数据库：SQLAlchemy 模型已避免 SQLite 专有语法，迁移需重写 Alembic；
- 换模型：实现 `LLMProvider` 接口，工具循环与确认机制不变。
