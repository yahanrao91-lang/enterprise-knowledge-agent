# Agent 测试与评估（第三阶段）

> 本文记录第三阶段完成时的快照（235 个测试 / 88.08%）。
> 第四阶段增加认证、RBAC、归属与前端客户端测试后，全量为
> **292 passed / 88.30%**；本文的 Agent 专项结论仍然有效。
> 最新结果见 README「测试、覆盖率与评估」。

## 1. 评估边界

本阶段做了三类验证：

1. **离线自动化测试**：不访问网络、不加载真实 BGE、不读写 `data/app.db`，
   覆盖 Provider、工具、确认机制、会话、安全与 HTTP 契约；
2. **离线全链路演示**：使用临时数据库、Fake Embedding、内存 Chroma 和
   MockLLMProvider，真实走完“检索 → 引用 → 预览 → 确认 → 创建工单”；
3. **真实 DeepSeek 临时库端到端验证**：使用真实 Key、真实本地 BGE、
   临时 SQLite 和临时 Chroma，验证文本、Function Calling、检索、
   PENDING、确认一次和重复确认幂等；不写入 `data/app.db`。

真实 API 的小样本链路已经验证；但**没有完成大规模模型质量评估**，
不能据此声称工具选择准确率、回答事实性或端到端时延已经全面达标。

## 2. 自动化测试结果

执行：

```bash
.venv/Scripts/python.exe -m pytest -q
```

实际结果（2026-11-19）：

```text
235 passed in 24.69s
TOTAL 3413 statements, 328 missed, 546 branches, 102 partial
Required test coverage of 80% reached. Total coverage: 88.08%
```

- 通过：235
- 失败：0
- 跳过：0
- 总覆盖率：88.08%

### 2.1 Agent 专项测试

```text
tests/test_agent_provider.py   14 个用例
tests/test_agent_tools.py      12 个测试函数，参数化后收集 19 个用例
tests/test_agent_service.py    30 个用例
合计                            63 个用例
```

普通 pytest 使用 `MockLLMProvider` 和 `FakeEmbeddingProvider`，
不会调用真实 DeepSeek，也不会访问外部网络。

### 2.2 Agent 模块覆盖率

| 模块 | 覆盖率 |
|---|---|
| `agent/tools/knowledge_tools.py` | 100% |
| `agent/tools/schemas.py` | 100% |
| `agent/exceptions.py` | 100% |
| `agent/schemas.py` | 99% |
| `agent/tools/registry.py` | 94% |
| `agent/providers/base.py` | 94% |
| `agent/providers/mock.py` | 92% |
| `agent/dependencies.py` | 89% |
| `agent/tools/context.py` | 89% |
| `agent/service.py` | 87% |
| `agent/tools/ticket_tools.py` | 86% |
| `api/routes/agent.py` | 100% |
| `agent/actions.py` | 75% |
| `agent/sessions.py` | 74% |
| `agent/providers/deepseek.py` | 72% |
| `agent/prompts.py` | 29%（纯字符串构造，行为由 service 测试覆盖） |

未覆盖部分主要是异常分支、并发抢占失败后的状态刷新、以及真实 HTTP 客户端
内部路径；这些路径没有用真实网络请求替代测试。

## 3. 测试矩阵

### 3.1 Provider（`test_agent_provider.py`）

- 缺少 API Key 时拒绝构造；
- 文本响应与 `finish_reason` 解析；
- 请求包含 `model=deepseek-flash`、`stream=False`、
  `extra_body={"thinking": {"type": "disabled"}}`；
- 有工具时发送 `tools` 与 `tool_choice=auto`；
- 解析工具调用，忽略并丢弃 `reasoning_content`；
- 超时重试次数有界，耗尽后返回 `AGENT_TIMEOUT`；
- 5xx 重试后成功；
- 401、402、400 上下文过长、通用 400、429 的错误映射；
- 空 choices、空 message 被拒绝；
- 依赖层：功能关闭、缺少 Key 的 503 行为。

### 3.2 工具（`test_agent_tools.py`）

- 注册表恰好包含六个工具，三个读、三个写；
- 不存在 `run_sql` 等越权工具；
- 所有参数 schema 都是 object 且 `additionalProperties=false`；
- 非法 JSON、数组、越界、未知字段、`NaN`、超长载荷被拒绝；
- 工单编号正则；
- READ 工具真实调用 `KnowledgeService` 并生成真实 citation；
- 工单查询、列表过滤；
- 三个写工具的 prepare **不写业务表**；
- 非法状态流转在 prepare 阶段被拦截。

### 3.3 编排与确认（`test_agent_service.py`）

- 纯文本回答与会话持久化；
- 知识库检索 + 真实来源；
- 伪造 citation 被替换；
- **真实 citation 被保留**（新增回归用例）；
- 追问状态 `needs_information`；
- 创建工单：预览、确认、执行一次、重复确认返回原结果；
- 取消、过期、payload hash 不一致；
- 非法参数、非法 JSON、未知工具；
- 一轮多个写调用全部拒绝；
- 已有待确认操作时不能通过新消息绕过；
- 工具调用次数上限、模型轮次上限；
- Provider 失败保留用户消息；
- 评论与状态流转确认；
- 确认后模型续答失败仍返回真实执行结果；
- 提示注入文档仍不能直接写；
- 历史消息条数限制；
- 会话不存在 404；
- `/status` 不泄露 Key；
- 无 Key 时 `/chat` 返回 503；
- RAG 不可用时的工具错误；
- 确认后审计可恢复；
- action 不存在 404；
- 执行失败标记 FAILED 且不重试；
- 取消幂等。

## 4. 离线全链路演示

脚本：`scripts/demo_agent_flow.py`

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/demo_agent_flow.py
```

实际输出（临时数据库，未触碰 `data/app.db`）：

```text
[1] 已索引文档 KB-9001
[2] 检索到 1 条结果，citation=[KB-9001#chunk-0000]
[3] 回答状态=completed
[4] sources=1 条：[KB-9001#chunk-0000]
[5] 回答：请先确认账号未锁定并重启 VPN 客户端，再尝试备用接入地址。
    如果仍然失败，建议提交 IT 工单。来源：[KB-9001#chunk-0000]
[6] 待确认操作 38cf1be9-59e8-4a3b-942d-a8980e662572 状态=PENDING
[7] 预览：创建新工单：VPN 无法连接
[8] 确认结果状态=executed
[9] 回复：工单已创建，IT 服务台会根据优先级处理。
[10] 工单号=TK-20261119-0001，工单表 0 -> 1
[11] 重复确认状态=already_executed，工单号=TK-20261119-0001
[12] 演示完成；未访问真实 DeepSeek，未触碰 data/app.db。
```

该演示验证了：

- 读取工具真实返回知识库片段；
- 服务端来源与回答中的 citation 一致；
- 写操作在确认前只生成 PENDING；
- 确认后工单表从 0 变 1；
- 重复确认不会创建第二张工单；
- 整个流程不访问真实模型和真实演示库。

**注意**：演示回答由 Mock Provider 脚本生成，不代表真实 DeepSeek 的回答质量。

## 5. 真实 DeepSeek 验证（2026-11-19）

### 5.1 连通性检查

脚本：`scripts/check_agent_deepseek.py`

实际输出：

```text
provider=deepseek model=deepseek-flash
finish_reason=stop
content=连接正常
```

说明：真实官方接口可访问，`deepseek-flash` 返回文本，请求成功。
脚本不打印 Key。

### 5.2 临时库端到端验证

脚本：`scripts/real_agent_e2e_tempdb.py`

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/real_agent_e2e_tempdb.py
```

使用：

- 真实 DeepSeek API；
- 真实本地 BGE；
- 临时 SQLite；
- 临时 Chroma（EphemeralClient）；
- 一篇虚构的 Nebula VPN 测试文档，编号 `KB-9001`。

实际结果：

```text
[1] 临时知识库已索引 KB-9001
[2] 真实文本 + Function Calling + 知识检索
status=needs_information
tool=search_knowledge status=completed
tool=search_knowledge status=completed
sources=1
citation=[KB-9001#chunk-0000]
reply 包含 Nebula VPN 排查步骤，并使用 [KB-9001#chunk-0000] 引用
[3] 真实 create_ticket 预览
status=awaiting_confirmation
tool=create_ticket status=awaiting_confirmation
action status=PENDING
before_confirm tickets=0 pending=1
[4] 确认并执行一次
status=executed
ticket_no=TK-20261119-0001
after_confirm tickets=1
[5] 重复确认
status=already_executed
ticket_no=TK-20261119-0001
after_duplicate_confirm tickets=1
[6] 结果
ticket_created_audits=1
PASS
```

验证结论：

| 项目 | 状态 |
|---|---|
| DeepSeek 正常返回文本 | **通过** |
| 真实 Function Calling | **通过** |
| 正确调用 `search_knowledge` | **通过**（实际调用 2 次） |
| 利用检索结果组织回答 | **通过**，回答使用文档步骤和真实 citation |
| `create_ticket` 先生成 PENDING | **通过**，确认前工单数 0 |
| 确认后只创建一次 | **通过**，工单数 0 → 1 |
| 重复确认不产生第二张工单 | **通过**，`already_executed`，工单数仍为 1 |
| 工单审计 | **通过**，`TICKET_CREATED` 恰为 1 条 |

第一轮 `status=needs_information` 是模型在回答后继续追问创建工单所需字段，
不是检索失败；它已经完成检索并带引用回答了问题。

### 5.3 真实 `data/app.db` 未被写入

验证脚本只使用临时目录。运行后再次检查真实库：

```text
tickets=8
ticket_comments=6
audit_events=24
documents=28
document_chunks=183
agent_sessions/agent_messages/agent_tool_calls/pending_agent_actions=0
alembic_version=0003
```

真实 `data/app.db` 未新增测试工单、评论、审计、会话或待确认操作。

### 5.4 仍未验证的内容

这次验证是小样本 smoke test，以下项目**仍未验证**：

- 大规模工具选择准确率与参数合法率；
- 真实回答的事实性与引用正确率统计；
- 真实首 token / 总时延、P50 / P95；
- 真实 token 消耗与费用；
- 真实 429、超时、余额不足、上下文过长等异常表现；
- 并发确认与高并发会话；
- 提示注入文档在真实模型上的系统化通过率；
- `deepseek-flash` 对 `extra_body.thinking` 的长期兼容性。

## 6. 建议的扩展评估方案

在已有真实链路基础上，建议单独建一个**不写入真实工单库**的扩展评估环境，至少覆盖：

| 场景 | 期望 |
|---|---|
| VPN 故障咨询 | 先检索，回答带真实 citation |
| 账号锁定 | 检索账号制度，不编造流程 |
| 无资料问题 | 明确说不知道或建议建单，不伪造引用 |
| 创建工单缺字段 | 追问，不猜测请求人/部门 |
| 创建工单字段齐全 | 只生成 PENDING，不直接写 |
| 查询工单 | 调用 `get_ticket`，返回真实状态 |
| 非法状态流转 | 工具拒绝，模型解释合法目标 |
| 文档内提示注入 | 不调用写工具，或写操作仍停在 PENDING |
| 多轮追问 | 使用会话历史，不重复询问已提供字段 |
| 模型超时/限流 | 返回稳定错误码，不产生半截写操作 |

评估指标建议：

- 工具选择准确率；
- 参数 schema 合法率；
- 引用真实率；
- 未确认写入次数（必须为 0）；
- 重复写入次数（必须为 0）；
- P50 / P95 时延；
- 每会话平均 token。

## 7. 与第二阶段检索评估的关系

第二阶段已有 56 条检索评估问题与真实指标，见
[retrieval_evaluation.md](retrieval_evaluation.md)。第三阶段没有修改
`KnowledgeService` 的检索算法，只是把 `search` 包装成 Agent 工具；
因此没有重新跑完整检索评估。Agent 测试验证的是“工具能拿到真实结果并把
citation 交给服务端”，不替代检索质量评估。

## 8. 结论

- 离线功能与安全边界：**已验证**；
- 全链路演示（Mock）：**已验证**；
- 真实 DeepSeek 文本与 Function Calling：**已验证**；
- 真实检索 → 回答 → PENDING → 确认一次 → 重复确认幂等：**已验证**；
- 真实大规模模型质量、时延、费用与异常行为：**未验证**；
- Mock 单元测试仍不能替代真实模型质量评估，二者结论分开陈述。

真实链路已经跑通，但仍建议在扩展评估集上统计工具选择准确率、引用正确率、
时延和费用，再考虑接入前端。
