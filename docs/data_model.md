# 数据模型

## 1. 关系总览

```text
┌──────────────────────────────┐
│           tickets            │
│──────────────────────────────│
│ id (PK)                      │
│ ticket_no (UNIQUE)           │
│ title / description          │
│ requester_name / department  │
│ category                     │
│ priority / status            │
│ assigned_to                  │
│ created_at / updated_at      │
└──────────────┬───────────────┘
               │ 1
       ┌───────┴────────┐
       │ N              │ N
┌──────▼─────────┐  ┌───▼────────────────────┐
│ticket_comments │  │     audit_events       │
│────────────────│  │────────────────────────│
│ id (PK)        │  │ id (PK)                │
│ ticket_id (FK) │  │ ticket_id (FK, NULL)   │
│ author_type    │  │ action                 │
│ author_name    │  │ actor_type             │
│ content        │  │ actor_name             │
│ created_at     │  │ details_json           │
└────────────────┘  │ created_at             │
                    └────────────────────────┘
```

- 一个工单有多条评论（删除工单时级联删除）。
- 一个工单有多条审计事件；`ticket_id` 允许为空，为未来系统级审计预留。
- 外键在 SQLite 连接层通过 `PRAGMA foreign_keys=ON` 强制启用。

## 2. tickets（工单表）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | INTEGER | PK, 自增 | 内部主键 |
| ticket_no | VARCHAR(32) | NOT NULL, UNIQUE, INDEX | 工单编号，`TK-YYYYMMDD-NNNN`；演示数据为 `DEMO-0001` |
| title | VARCHAR(200) | NOT NULL | 问题标题 |
| description | TEXT | NOT NULL | 问题描述 |
| requester_name | VARCHAR(100) | NOT NULL | 请求人姓名 |
| requester_department | VARCHAR(100) | NOT NULL | 请求人部门 |
| category | VARCHAR(50) | NOT NULL, INDEX | 问题分类，服务层统一转大写，默认 `OTHER` |
| priority | VARCHAR(32) | NOT NULL, INDEX, CHECK | 优先级枚举 |
| status | VARCHAR(32) | NOT NULL, INDEX, CHECK | 状态枚举 |
| assigned_to | VARCHAR(100) | NULL | 处理人（当前未开放修改接口） |
| created_at | DATETIME | NOT NULL | UTC 创建时间 |
| updated_at | DATETIME | NOT NULL | UTC 更新时间，评论/流转时刷新 |

索引：

- `ix_tickets_ticket_no`（唯一）
- `ix_tickets_status`
- `ix_tickets_priority`
- `ix_tickets_category`
- `ix_tickets_created_at`（列表默认排序）

### 枚举取值

| 字段 | 取值 |
|---|---|
| priority | `LOW` / `NORMAL` / `HIGH` / `URGENT` |
| status | `NEW` / `IN_PROGRESS` / `WAITING_USER` / `RESOLVED` / `CLOSED` / `CANCELLED` |

SQLite 使用 `VARCHAR + CHECK`（`native_enum=False`）存储枚举值，便于跨库迁移。

## 3. ticket_comments（评论表）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | INTEGER | PK, 自增 | 评论 id |
| ticket_id | INTEGER | NOT NULL, FK -> tickets.id, INDEX | 所属工单；`ON DELETE CASCADE` |
| author_type | VARCHAR(32) | NOT NULL, CHECK | `USER` / `AGENT` / `SYSTEM` |
| author_name | VARCHAR(100) | NOT NULL | 评论人姓名 |
| content | TEXT | NOT NULL | 评论内容（1～2000 字符，由 Schema 校验） |
| created_at | DATETIME | NOT NULL | UTC 创建时间 |

关系：`Ticket.comments`，按 `created_at` 正序返回。

## 4. audit_events（审计日志表）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | INTEGER | PK, 自增 | 审计事件 id |
| ticket_id | INTEGER | NULL, FK -> tickets.id, INDEX | 关联工单；`ON DELETE SET NULL` |
| action | VARCHAR(32) | NOT NULL, INDEX, CHECK | `TICKET_CREATED` / `COMMENT_ADDED` / `STATUS_CHANGED` |
| actor_type | VARCHAR(32) | NOT NULL, CHECK | 操作人类型 |
| actor_name | VARCHAR(100) | NOT NULL | 操作人姓名 |
| details_json | JSON | NOT NULL | 结构化详情，默认 `{}` |
| created_at | DATETIME | NOT NULL | UTC 事件时间 |

审计记录只追加、不修改。当前通过 `GET /tickets/{id}/audit` 查询。

### details_json 示例

创建工单：

```json
{
  "ticket_no": "TK-20261119-0001",
  "title": "公司 VPN 连不上",
  "priority": "HIGH",
  "status": "NEW"
}
```

状态变更：

```json
{
  "from_status": "NEW",
  "to_status": "IN_PROGRESS",
  "note": "已受理，开始排查"
}
```

添加评论：

```json
{
  "comment_id": 7,
  "author_type": "AGENT"
}
```

## 5. 一致性规则

1. 创建工单：`tickets` 与 `TICKET_CREATED` 审计在同一事务提交。
2. 添加评论：`ticket_comments`、`tickets.updated_at`、`COMMENT_ADDED` 审计同一事务。
3. 状态流转：`tickets.status`、`updated_at`、`STATUS_CHANGED` 审计同一事务。
4. 任何写入异常都会回滚全部变更。
5. 工单编号唯一约束是最终防线，服务层会自动重试自动编号冲突。

## 6. 演示数据

`scripts/seed_demo.py` 创建 8 条 `DEMO-` 前缀工单：

| 编号 | 场景 | 优先级 | 状态 |
|---|---|---|---|
| DEMO-0001 | VPN 连接失败 | HIGH | NEW |
| DEMO-0002 | Wi-Fi 无法连接 | NORMAL | IN_PROGRESS |
| DEMO-0003 | 企业邮箱无法登录 | URGENT | WAITING_USER |
| DEMO-0004 | 软件安装申请 | LOW | RESOLVED |
| DEMO-0005 | 打印机故障 | NORMAL | CLOSED |
| DEMO-0006 | 笔记本电池异常 | NORMAL | CANCELLED |
| DEMO-0007 | VPN 权限申请 | LOW | NEW |
| DEMO-0008 | 会议室投影仪无信号 | HIGH | IN_PROGRESS |

合计 6 条评论、24 条审计事件（8 次创建 + 10 次流转 + 6 次评论）。
所有个人信息均为虚构。

## 7. 存储与迁移说明

- 数据库文件：`data/app.db`，已被 `.gitignore` 忽略。
- 第二阶段已引入 Alembic：`0001` 为第一阶段基线，`0002` 新增知识库表。
- 第三阶段 `0003` 新增 Agent 会话、消息、工具调用与待确认操作表。
- 第四阶段 `0004` 新增 `users` 表，以及 `tickets.created_by_user_id`、
  `agent_sessions.user_id`、`audit_events.actor_user_id` 三个可空外键；
  历史行保持 `NULL`。
- 应用启动时执行 `upgrade_database()`；遗留数据库会先校验结构与列，再 stamp 基线。
- 时间字段为 UTC naive datetime，JSON 序列化不带时区后缀。
- 迁移与备份细节见 [database_migration.md](database_migration.md)。

## 8. 知识库表（第二阶段）

### 8.1 documents

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| document_code | VARCHAR(32) | 唯一，`KB-NNNN` |
| title | VARCHAR(300) | 文档标题 |
| original_filename | VARCHAR(255) | 清洗后的原始文件名 |
| stored_filename | VARCHAR(255) | UUID 磁盘文件名 |
| storage_path | VARCHAR(500) | 唯一，项目内相对路径 |
| file_extension | VARCHAR(16) | `.pdf` / `.docx` / `.md` / `.txt` |
| file_size | INTEGER | 字节数 |
| content_sha256 | VARCHAR(64) | 唯一，内容去重 |
| category | VARCHAR(50) | 业务分类，非权限 |
| department | VARCHAR(100) | 业务部门，非权限 |
| version | VARCHAR(32) | 文档版本 |
| source | VARCHAR(200) | 来源说明，可空 |
| tags | JSON | 标签数组 |
| status | VARCHAR | `PENDING` / `INDEXING` / `READY` / `FAILED` |
| error_message | TEXT | 失败原因 |
| parser_name | VARCHAR(50) | `markdown` / `txt` / `docx` / `pypdf` |
| chunk_count | INTEGER | 文本块数量 |
| char_count | INTEGER | 文本块字符总数 |
| indexed_at | DATETIME | 最近成功索引时间 |
| created_at / updated_at | DATETIME | 审计时间 |

索引：`document_code`、`content_sha256` 唯一；`category`、`department`、`status` 普通索引。

### 8.2 document_chunks

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| document_id | INTEGER | 外键 → documents.id，级联删除 |
| chunk_uid | VARCHAR(128) | 唯一，Chroma 向量 ID |
| chunk_index | INTEGER | 文档内序号，从 0 开始 |
| content | TEXT | 文本块内容 |
| char_count | INTEGER | 字符数 |
| heading | VARCHAR(500) | 最近标题，可空 |
| page_number | INTEGER | PDF 页码，可空 |
| start_offset / end_offset | INTEGER | 原文偏移，用于回溯 |
| created_at | DATETIME | 创建时间 |

约束：`(document_id, chunk_index)` 唯一；`chunk_uid` 唯一；`document_id` 索引。

### 8.3 关系

```text
documents 1 ──── N document_chunks
     │
     └── content_sha256 唯一，用于内容去重

document_chunks.chunk_uid ──── Chroma 向量 ID
```

SQLite 保存文档与文本块的事实数据；Chroma 保存可重建的向量索引。删除顺序为
“向量 → SQLite → 原始文件”，并通过 `/api/v1/knowledge/integrity` 检查跨存储残留。

## 9. Agent 表（第三阶段）

### 9.1 agent_sessions

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | VARCHAR(36) | 主键，UUID |
| status | VARCHAR(32) | `ACTIVE` / `CLOSED` |
| requester_name | VARCHAR(100) | 可空 |
| requester_department | VARCHAR(100) | 可空 |
| created_at / updated_at | DATETIME | UTC 时间 |

### 9.2 agent_messages

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| session_id | VARCHAR(36) | 外键 → agent_sessions.id，级联删除，索引 |
| role | VARCHAR(16) | `USER` / `ASSISTANT` / `TOOL` / `SYSTEM` |
| kind | VARCHAR(32) | `TEXT` / `TOOL_RESULT` / `CONFIRMATION_REQUEST` / `ERROR` |
| content | TEXT | 可空；工具结果会截断 |
| created_at | DATETIME | UTC 时间 |

### 9.3 agent_tool_calls

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| session_id | VARCHAR(36) | 外键 → agent_sessions.id，级联删除，索引 |
| round_index | INTEGER | 模型轮次 |
| llm_tool_call_id | VARCHAR(128) | 模型返回的工具调用 ID，索引 |
| tool_name | VARCHAR(64) | 白名单工具名 |
| arguments_json | TEXT | 严格校验后的规范化参数 |
| is_write | BOOLEAN | 是否写工具 |
| status | VARCHAR(32) | `REQUESTED` / `AWAITING_CONFIRMATION` / `COMPLETED` / `FAILED` / `REJECTED` / `CANCELLED` |
| result_json | TEXT | 可空，执行结果 |
| error_code / error_message | VARCHAR / TEXT | 可空，稳定错误码与公开说明 |
| pending_action_id | VARCHAR(36) | 可空，关联待确认操作，索引 |
| created_at / updated_at | DATETIME | UTC 时间 |

### 9.4 pending_agent_actions

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | VARCHAR(36) | 主键，UUID |
| session_id | VARCHAR(36) | 外键 → agent_sessions.id，级联删除，索引 |
| tool_call_id | VARCHAR(128) | 模型工具调用 ID，索引 |
| tool_name | VARCHAR(64) | 写工具名 |
| action_payload_json | TEXT | 规范化 JSON 载荷 |
| payload_hash | VARCHAR(64) | SHA-256，确认时重算 |
| preview_json | TEXT | 人类可读预览 |
| status | VARCHAR(32) | `PENDING` / `CONFIRMED` / `CANCELLED` / `EXPIRED` / `EXECUTED` / `FAILED` |
| expires_at | DATETIME | TTL 截止时间 |
| confirmed_at / executed_at | DATETIME | 可空 |
| result_json | TEXT | 可空，执行结果或失败信息 |
| created_at | DATETIME | UTC 时间 |

关系：一个会话有 N 条消息、N 次工具调用；一次写工具调用最多关联一条待确认操作。
删除会话时级联删除消息、工具调用和待确认操作；不会删除已创建的工单、评论或审计。

### 9.5 不落库的内容

- DeepSeek API Key；
- 请求头与供应商原始响应体；
- `reasoning_content` / 内部推理；
- 服务端堆栈；
- 未经截断的超长工具结果。


## 10. 用户与归属（第四阶段）

### 10.1 users

| 字段 | 类型 | 约束 / 说明 |
|---|---|---|
| id | INTEGER | 主键 |
| username | VARCHAR(32) | 唯一，小写字母/数字/`._-` |
| display_name | VARCHAR(64) | 显示名 |
| department | VARCHAR(64) | 部门 |
| role | VARCHAR(16) | `EMPLOYEE` / `IT_SUPPORT` / `ADMIN` |
| password_hash | VARCHAR(255) | Argon2id，不返回、不记录 |
| is_active | BOOLEAN | 禁用后所有请求 401 |
| token_version | INTEGER | 递增即吊销旧 Token |
| last_login_at | DATETIME | 可空 |
| created_at / updated_at | DATETIME | UTC 时间 |

### 10.2 归属列

| 表 | 列 | 说明 |
|---|---|---|
| tickets | created_by_user_id | 可空外键；历史 8 条工单为 `NULL` |
| agent_sessions | user_id | 可空外键；历史会话为 `NULL` |
| audit_events | actor_user_id | 可空外键；历史审计为 `NULL` |

- 员工只能读取 `created_by_user_id = 当前用户` 的工单；
- 历史工单不属于任何员工，只有 `IT_SUPPORT` / `ADMIN` 可见；
- Agent 会话、消息、待确认操作按会话的 `user_id` 隔离；
- 身份字段由后端注入，不接受客户端或模型指定。
