# Agent 工具契约（第三阶段）

## 1. 总原则

Agent 只能调用注册表中**固定六个**工具：

| 类型 | 工具 |
|---|---|
| READ | `search_knowledge`、`get_ticket`、`list_tickets` |
| WRITE | `create_ticket`、`add_ticket_comment`、`transition_ticket` |

契约由代码强制执行，不依赖提示词：

1. 工具名必须精确匹配，未知名称直接拒绝；
2. 参数必须是合法 JSON 对象，不接受数组、`NaN`、`Infinity` 或超长载荷；
3. Pydantic 模型全部 `extra="forbid"`，未知字段直接失败；
4. 所有字符串去除首尾空白；
5. 校验失败会形成工具错误结果，模型必须向用户说明，不能继续假定成功；
6. 写工具的准备阶段只做只读检查，执行只由独立 confirm 接口触发；
7. 没有任何 SQL、Shell、文件路径、`eval`/`exec` 或动态导入入口。

统一处理流程：

```text
模型 tool_calls
  → 名称白名单
  → JSON 解析（拒绝非标准常量）
  → Pydantic 严格校验
  → READ：立即执行 / WRITE：生成预览
  → 结果持久化到 agent_tool_calls
  → 结果作为 tool 消息送回模型
```

## 2. 公共数据约定

### 2.1 工单编号

```text
^[A-Z][A-Z0-9-]{2,31}$
```

正常工单形如 `TK-20261119-0001`；种子演示数据可能使用 `DEMO-...`。
工具会先按 `ticket_no` 做只读查询得到数字主键，再调用既有工单 Service，
不改变原有 API 的 ID 语义。

### 2.2 枚举

- 优先级：`LOW` / `NORMAL` / `HIGH` / `URGENT`
- 状态：`NEW` / `IN_PROGRESS` / `WAITING_USER` / `RESOLVED` / `CLOSED` / `CANCELLED`
- 终态：`CLOSED` / `CANCELLED`，不可再流转

合法流转：

| 当前 | 允许目标 |
|---|---|
| `NEW` | `IN_PROGRESS`、`CANCELLED` |
| `IN_PROGRESS` | `WAITING_USER`、`RESOLVED`、`CANCELLED` |
| `WAITING_USER` | `IN_PROGRESS`、`CANCELLED` |
| `RESOLVED` | `CLOSED`、`IN_PROGRESS` |
| `CLOSED` | 无 |
| `CANCELLED` | 无 |

流转向工具只检查这些边；真正的状态机仍由 `tickets.service.transition_ticket`
再次校验并写审计。

### 2.3 工具结果

成功：

```json
{"status": "ok", "...": "工具特定字段"}
```

需要确认：

```json
{
  "status": "awaiting_confirmation",
  "action": "create_ticket",
  "summary": "创建新工单：VPN 无法连接",
  "fields": {},
  "warnings": []
}
```

失败会以工具错误消息送回模型，包含稳定的 `error_code` 和可公开说明，
不包含密钥、请求头、堆栈或供应商原始响应。

## 3. READ 工具

### 3.1 `search_knowledge`

**用途**：检索本地企业知识库，回答制度、流程、VPN、账号、设备等问题前优先调用。

**参数模型**：`SearchKnowledgeArgs`

| 字段 | 类型 | 必填 | 约束 | 默认 |
|---|---|---|---|---|
| `query` | string | 是 | 2–1000 字符 | — |
| `top_k` | integer | 否 | 1–5 | 3 |
| `category` | string \| null | 否 | 1–50 字符 | null |

**返回**：

```json
{
  "status": "ok",
  "query": "VPN 连不上",
  "total": 3,
  "results": [
    {
      "citation": "KB-1001#chunk-0003",
      "document_code": "KB-1001",
      "document_title": "VPN 使用与故障排查",
      "filename": "vpn-guide.md",
      "chunk_uid": "KB-1001#chunk-0003",
      "chunk_index": 3,
      "page_number": null,
      "content": "……真实片段……",
      "score": 0.83
    }
  ]
}
```

**副作用**：无。服务端同时把真实来源写入 `ToolContext.sources`，供 HTTP 响应
`/chat` 返回；模型文本中的 citation 会被校验。

**错误**：

| `error_code` | 含义 |
|---|---|
| `KNOWLEDGE_SERVICE_UNAVAILABLE` | RAG 服务未就绪或调用异常 |
| `INVALID_TOOL_ARGUMENTS` | 参数非法 |

### 3.2 `get_ticket`

**用途**：按工单编号查询详情、状态与最近评论。

**参数模型**：`GetTicketArgs`

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `ticket_no` | string | 是 | 3–32 字符，匹配工单编号正则 |

**返回**：工单摘要、描述字段与最多 20 条最近评论。评论包含 `author_name`、
`author_type`、`content`、`created_at`。

**错误**：

| `error_code` | 含义 |
|---|---|
| `TICKET_NOT_FOUND` | 工单不存在 |
| `TICKET_PERSISTENCE_ERROR` | 读取失败 |

### 3.3 `list_tickets`

**用途**：按状态、优先级、分类查询工单列表。

**参数模型**：`ListTicketsArgs`

| 字段 | 类型 | 必填 | 约束 | 默认 |
|---|---|---|---|---|
| `status` | enum \| null | 否 | `TicketStatus` | null |
| `priority` | enum \| null | 否 | `TicketPriority` | null |
| `category` | string \| null | 否 | 1–50 字符，查询时转大写 | null |
| `limit` | integer | 否 | 1–20 | 5 |

**返回**：`total`、`returned`、`items`（工单摘要数组）。有上限，不允许无界查询。

## 4. WRITE 工具

写工具采用**两阶段**：

```text
准备（模型请求时）
  ├── 只读检查工单是否存在 / 状态是否可流转
  ├── 生成 preview
  └── pending_agent_actions(PENDING)，不写业务表
执行（人工 HTTP confirm 时）
  ├── 校验 action 状态、过期与 payload hash
  ├── 条件 UPDATE 抢占 PENDING → CONFIRMED
  ├── 调用既有工单 Service
  └── EXECUTED / FAILED，写工具审计与工单审计
```

### 4.1 `create_ticket`

**参数模型**：`CreateTicketArgs`

| 字段 | 类型 | 必填 | 约束 | 默认 |
|---|---|---|---|---|
| `title` | string | 是 | 1–200 字符 | — |
| `description` | string | 是 | 1–5000 字符 | — |
| `requester_name` | string | 是 | 1–100 字符 | — |
| `requester_department` | string | 是 | 1–100 字符 | — |
| `category` | string | 否 | 1–50 字符，执行时转大写 | `OTHER` |
| `priority` | enum | 否 | `TicketPriority` | `NORMAL` |

**准备结果**：

```json
{
  "action": "create_ticket",
  "summary": "创建新工单：VPN 无法连接",
  "fields": {
    "title": "VPN 无法连接",
    "description": "客户端提示连接超时",
    "requester_name": "张三",
    "requester_department": "市场部",
    "category": "VPN",
    "priority": "HIGH"
  },
  "warnings": ["创建后会立即产生一条不可撤销的工单记录"]
}
```

**执行结果**：真实 `ticket_no`、标题、状态、优先级、分类、请求人。
工单编号由既有 `TK-YYYYMMDD-NNNN` 生成器分配，模型不能指定编号。

**重复风险控制**：确认接口只执行一次；重复确认不会创建第二张工单，而是返回
第一次的真实结果和 `already_executed` 状态。

### 4.2 `add_ticket_comment`

**参数模型**：`AddTicketCommentArgs`

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `ticket_no` | string | 是 | 3–32 字符，匹配工单编号正则 |
| `content` | string | 是 | 1–2000 字符 |
| `author_name` | string | 是 | 1–100 字符 |

**准备检查**：工单必须存在；预览包含工单标题和当前状态。
**执行结果**：`comment_id`、`ticket_no`、作者、内容、创建时间。
**副作用**：新增评论并写 `COMMENT_ADDED` 审计（由既有 Service 负责）。

### 4.3 `transition_ticket`

**参数模型**：`TransitionTicketArgs`

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `ticket_no` | string | 是 | 3–32 字符，匹配工单编号正则 |
| `to_status` | enum | 是 | `TicketStatus` |
| `comment` | string \| null | 否 | ≤500 字符 |

**准备检查**：

- 工单必须存在；
- `to_status` 必须在当前状态允许的目标集合内，否则直接返回
  `INVALID_TRANSITION`，并附带 `from_status`、`to_status`、
  `allowed_transitions`，不生成待确认操作。

**执行结果**：`ticket_no`、标题、`from_status`、`to_status`、执行人。
执行时既有 Service 会再次校验状态机，并写 `STATUS_CHANGED` 审计，
执行人类型为 `AGENT`。

## 5. 确认接口契约

### `POST /api/v1/agent/actions/{action_id}/confirm`

- `action_id`：36 位 UUID；
- 请求体：无；
- 不接受任何“确认文本”；
- 只有 `PENDING` 且未过期的操作会执行；
- 执行前重新校验保存的参数与 SHA-256 payload hash；
- 使用条件更新抢占执行权，保证并发下只执行一次；
- 重复确认：
  - 已执行：返回原结果，`status=already_executed`；
  - 已取消/已过期/已失败：返回明确的状态冲突。

成功响应核心字段：

```json
{
  "session_id": "…",
  "action_id": "…",
  "status": "executed",
  "reply": "已创建工单 TK-20261119-0001……",
  "result": {"ticket_no": "TK-20261119-0001"},
  "sources": [],
  "pending_action": null,
  "tool_events": []
}
```

### `POST /api/v1/agent/actions/{action_id}/cancel`

只能取消 `PENDING` 操作；不会写入任何业务数据。已执行或已过期返回 409。

### 过期

默认 TTL 10 分钟（`AGENT_PENDING_ACTION_TTL_MINUTES`）。过期后：

- 状态标记 `EXPIRED`；
- 工具调用标记 `FAILED`；
- confirm 返回 409；
- 不会执行任何写操作。

## 6. 错误码汇总

### 工具层

| 错误码 | 触发 |
|---|---|
| `UNKNOWN_TOOL` | 模型请求不在六个工具白名单内 |
| `INVALID_TOOL_ARGUMENTS` | JSON 非法、非对象、超长、含未知字段、类型/范围错误、含 NaN |
| `TICKET_NOT_FOUND` | 工单编号不存在 |
| `INVALID_TRANSITION` | 目标状态不在合法流转表 |
| `DUPLICATE_TICKET_NO` | 编号冲突（理论上由生成器避免） |
| `TICKET_PERSISTENCE_ERROR` | 工单 Service 持久化失败 |
| `KNOWLEDGE_SERVICE_UNAVAILABLE` | RAG 检索不可用 |

### 待确认操作

| 错误码 | HTTP |
|---|---|
| `PENDING_ACTION_NOT_FOUND` | 404 |
| `PENDING_ACTION_EXPIRED` | 409 |
| `PENDING_ACTION_STATE_CONFLICT` | 409 |
| `PENDING_ACTION_HASH_MISMATCH` | 409 |

### Agent / Provider

见 [agent_architecture.md](agent_architecture.md#53-错误与重试)。

## 7. 契约测试

对应测试文件：

- `tests/test_agent_tools.py`：白名单、严格参数、读写分离、预览不落库、状态机；
- `tests/test_agent_service.py`：正常确认、重复确认、取消、过期、hash 不一致、
  多写拒绝、待确认绕过、轮次与工具次数上限、提示注入；
- `tests/test_agent_provider.py`：请求参数、思考关闭、工具解析、错误映射与重试。
