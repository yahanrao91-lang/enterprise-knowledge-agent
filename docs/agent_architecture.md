# AI Agent 架构（第三阶段）

## 1. 目标与边界

第三阶段在既有工单后端与本地 RAG 知识库之上，增加一个**真正调用大模型并执行工具**
的后端 Agent。它需要：

- 理解员工的自然语言请求；
- 判断是否需要检索企业知识库；
- 调用既有 `KnowledgeService` 获取真实片段与引用；
- 基于工具返回的数据回答，而不是凭空生成；
- 判断是否需要创建工单、查询工单、评论或流转；
- 对写操作先展示预览，等待人工通过独立 HTTP 接口确认；
- 持久化会话、工具请求、确认与执行结果；
- 对超时、限流、鉴权、余额、上下文过长、参数非法、RAG 不可用等失败做归一化处理。

第四阶段已补充登录、RBAC 与 Streamlit 工作台。下文的 Agent 设计保持不变，
但所有 `/agent` 接口现在都要求 Bearer Token，并按登录身份注入请求人、
过滤会话归属。详见 [authentication.md](authentication.md)、
[rbac_design.md](rbac_design.md) 与 [frontend_design.md](frontend_design.md)。

## 2. Chatbot 与 Agent 的区别

| 维度 | 普通 Chatbot | 本项目 Agent |
|---|---|---|
| 数据来源 | 模型参数或拼接的固定上下文 | 通过工具实时查询知识库与工单库 |
| 能否产生业务副作用 | 通常不能 | 可以，但写操作必须人工确认 |
| 引用 | 容易编造 | 服务端独立收集真实来源，模型引用经校验 |
| 失败处理 | 通常只返回一段错误文本 | 稳定错误码、有限重试、写操作绝不自动重试 |
| 可审计性 | 往往只有聊天记录 | 会话、消息、工具调用、待确认操作、工单审计 |

Agent 不是“把工单 API 交给模型随意调用”。本项目的核心是**受控工具调用**：
白名单、严格参数校验、读写分离、写操作二次确认、幂等与审计。

## 3. 总体结构

```text
POST /api/v1/agent/chat
        │
        ▼
  AgentService.chat
        │  1. 创建/恢复会话；先持久化用户消息
        │  2. 读取最近 N 条历史（AGENT_HISTORY_MESSAGE_LIMIT）
        │  3. 构造 system + history + user
        ▼
  LLMProvider.complete (DeepSeek Chat Completions)
        │
        ├── 无工具调用 ──► 校验引用 ──► 持久化助手回复 ──► completed / needs_information
        │
        └── 有工具调用
                │
                ├── 读工具：直接执行（RAG / 工单查询）
                │        └── 结果写入 agent_tool_calls + agent_messages
                │
                └── 写工具：只准备预览
                         └── pending_agent_actions(PENDING)
                                  │
                                  ▼
                    POST /agent/actions/{id}/confirm
                                  │
                         条件 UPDATE 抢占执行权
                                  │
                         调用既有工单 Service 执行
                                  │
                     EXECUTED / FAILED + 工具审计 + 工单审计
                                  │
                         把结果追加为 tool 消息，再次调用模型生成最终答复
```

## 4. 模块划分

```text
src/enterprise_knowledge_agent/agent/
├── providers/
│   ├── base.py          # LLMProvider 协议、LLMResponse、LLMToolCall
│   ├── deepseek.py      # 官方 OpenAI 兼容接口 + 错误归一化 + 有界重试
│   └── mock.py          # 离线测试脚本 Provider
├── tools/
│   ├── schemas.py       # 六个工具的严格 Pydantic 参数模型
│   ├── context.py       # ToolContext、来源收集、ToolOutcome
│   ├── knowledge_tools.py
│   ├── ticket_tools.py
│   └── registry.py      # 白名单注册表、JSON Schema、严格解析
├── actions.py           # Pending Action 生命周期
├── sessions.py          # 会话、消息、工具调用持久化
├── service.py           # 有界工具循环、确认后续答
├── prompts.py           # 系统提示词
├── schemas.py           # HTTP 请求/响应
├── dependencies.py      # FastAPI 依赖
└── exceptions.py        # 稳定错误码
```

所有业务能力复用第一阶段和第二阶段的服务：

- `KnowledgeService.search(...)`：不经过自身 HTTP，不复制检索逻辑；
- `tickets.service.create_ticket / get_ticket / list_tickets / add_comment /
  transition_ticket`：不复制状态机、编号生成和审计逻辑。

## 5. DeepSeek 接入

### 5.1 官方参数

| 配置 | 值 |
|---|---|
| Base URL | `https://api.deepseek.com` |
| Model | `deepseek-flash` |
| 协议 | OpenAI 兼容 Chat Completions |
| SDK | 官方 `openai` Python 包 |
| 工具调用 | Function Calling / `tools` |
| 关闭思考 | `extra_body={"thinking": {"type": "disabled"}}` |

不使用已废弃的 `deepseek-chat` / `deepseek-reasoner`，也不接入未经验证的第三方
模型代理。模型名、Base URL、超时和重试次数均来自配置。

### 5.2 Provider 抽象

`LLMProvider` 只有两个公开属性 `name` / `model` 和一个方法：

```python
def complete(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
) -> LLMResponse: ...
```

`LLMResponse` 只保留 `content`、`tool_calls`、`finish_reason`。DeepSeek 返回的
`reasoning_content`、原始响应体、请求头和 usage 详情不会进入业务层，也不会持久化。

### 5.3 错误与重试

Provider 将 `openai` 异常转换为项目自己的 `AgentError`：

| 情况 | 项目错误码 | HTTP |
|---|---|---|
| 未配置 Key | `AGENT_NOT_CONFIGURED` | 503 |
| 功能关闭 | `AGENT_DISABLED` | 503 |
| 超时 | `AGENT_TIMEOUT` | 504 |
| 连接失败 / 5xx | `AGENT_PROVIDER_ERROR` | 502 |
| 429 | `AGENT_RATE_LIMITED` | 503 |
| 401 / 403 | `AGENT_AUTH_FAILED` | 503 |
| 402 | `AGENT_INSUFFICIENT_BALANCE` | 503 |
| 上下文过长 | `AGENT_CONTEXT_TOO_LONG` | 400 |
| 空响应 | `AGENT_EMPTY_RESPONSE` | 502 |

只对**无副作用的模型请求**做有界重试：超时、连接失败、限流和 5xx，默认最多
`agent_llm_max_retries=2` 次。工具执行（尤其写操作）从不自动重试。

## 6. 有界工具循环

`AgentService` 默认：

- 最多 5 轮模型调用（`AGENT_MAX_TOOL_ROUNDS`）；
- 最多 5 次工具调用（`AGENT_MAX_TOOL_CALLS`）；
- 每次最多返回 6 个白名单工具；
- 工具消息送入模型前截断到 8000 字符；
- 历史最多 12 条文本消息（`AGENT_HISTORY_MESSAGE_LIMIT`）。

规则：

1. 模型返回的每个工具调用都按原始顺序处理并持久化；
2. 未知工具、非法 JSON、Pydantic 校验失败都会形成工具错误结果，不会静默丢弃；
3. 超出工具次数上限的调用标记 `TOOL_CALL_LIMIT_EXCEEDED`，不会执行；
4. 同一轮出现多个写调用时全部拒绝，避免一次确认执行多个业务变更；
5. 同一轮已有写操作进入待确认后，后续调用标记 `NOT_EXECUTED_PENDING_CONFIRMATION`；
6. 轮次耗尽返回 `status=failed`，不会无限循环；
7. 会话已有 PENDING 写操作时，新消息不能再准备新的写操作。

## 7. 写操作两阶段模型

### 7.1 准备阶段（模型可见）

写工具只做只读检查：

- `add_ticket_comment` / `transition_ticket` 先按 `ticket_no` 读取工单；
- `transition_ticket` 先用既有状态机检查目标状态；
- 构造人类可读的 `preview`；
- 写入 `pending_agent_actions`，状态 `PENDING`；
- `agent_tool_calls` 状态 `AWAITING_CONFIRMATION`；
- 返回 `status=awaiting_confirmation`，**不写工单、不写评论、不改状态**。

### 7.2 确认阶段（独立 HTTP）

`POST /api/v1/agent/actions/{action_id}/confirm`：

1. 校验操作存在且未过期；
2. 重算 `payload_hash`，不一致直接拒绝并标记 `FAILED`；
3. 重新用 Pydantic 校验已保存参数；
4. 使用条件更新 `PENDING -> CONFIRMED` 抢占执行权；
5. 调用既有工单 Service 执行；
6. 成功标记 `EXECUTED`，失败标记 `FAILED`；
7. 更新工具调用审计与工具结果消息；
8. 把执行结果作为 `tool` 消息追加，再次调用模型生成最终答复；
9. 若续答失败，仍返回真实执行结果，避免用户误以为未执行而重复提交。

`confirm` 接口不接受模型文本或“用户口头确认”，模型也不能自行调用确认逻辑。

## 8. 会话与审计

### 8.1 表

| 表 | 作用 |
|---|---|
| `agent_sessions` | 会话 ID、请求人、状态、时间 |
| `agent_messages` | 用户 / 助手 / 工具消息，区分 TEXT、TOOL_RESULT、CONFIRMATION_REQUEST、ERROR |
| `agent_tool_calls` | 每轮工具请求、参数、读写标记、状态、结果、错误、关联 Action |
| `pending_agent_actions` | 写操作载荷、hash、预览、状态、过期、确认/执行时间、结果 |

以上表由 Alembic `0003_agent_tables` 创建，不重建既有数据库。

### 8.2 历史还原

- 跨轮对话只用 `USER` / `ASSISTANT` 且 `kind=TEXT` 的最近 N 条消息；
- 工具请求与结果保存在 `agent_tool_calls` / `agent_messages`，可通过
  `GET /agent/sessions/{id}/messages` 还原；
- 不把 OpenAI 的 `reasoning_content`、API Key、堆栈写入任何表；
- 工具结果持久化截断到 8000 字符，避免数据库和上下文无限增长；
- 用户消息在调用模型前先提交，Provider 失败也不会删除。

## 9. 引用与来源

- `search_knowledge` 工具直接调用 `KnowledgeService.search`；
- 服务端把每条结果的 `citation`、文档编号、标题、chunk、页码和片段收集到
  `ToolContext.sources`；
- `/chat` 返回的 `sources` 只来自这里，不解析模型文本；
- 最终回复中形如 `[KB-1001#chunk-0003]` 的引用会与真实来源比对，
  不存在的引用替换为 `[未验证引用]`；
- 模型可以生成文字，但不能把编造的引用变成 API 的可信来源。

## 10. 与前端的关系

本阶段只有后端 API。可以让未来的前端实现：

- 聊天窗口；
- 展示 `sources` 与 citation；
- 展示 `pending_action.preview`；
- 调用 confirm / cancel；
- 展示工具审计与会话历史。

第四阶段已实现登录与三角色 RBAC：`/agent` 需要 Bearer Token，会话、
待确认操作与工单查询均按当前用户归属过滤；管理员可查看全部。
仍未实现多租户与按部门的知识权限。
