# RBAC 与数据归属设计（第四阶段）

## 1. 原则

1. **后端是唯一授权边界。** Streamlit 根据角色隐藏页面只是交互优化；
   直接调用 API 仍会得到 403/404。
2. **角色来自数据库，不来自 Token。** 每个请求重新读取 `users.role`。
3. **身份字段由服务端注入。** 工单请求人、评论作者、状态操作人、
   Agent 工具上下文都来自认证后的 `Principal`，请求体或模型参数不能指定。
4. **越权请求不产生副作用。** 权限检查在业务写入之前完成；
   被拒绝的确认、评论、流转不会修改任何表。

## 2. 角色矩阵

| 能力 | EMPLOYEE | IT_SUPPORT | ADMIN |
|---|---|---|---|
| 创建工单 | ✅ 自己为请求人 | ✅ | ✅ |
| 查看工单列表 | 仅自己创建 | 全部 | 全部 |
| 查看工单详情/评论/审计 | 仅自己 | 全部 | 全部 |
| 评论 | 仅自己的工单 | 全部 | 全部 |
| 状态流转 | ❌ 403 | ✅ | ✅ |
| 知识库检索 | ✅ | ✅ | ✅ |
| 上传/删除/重建知识文档 | ❌ 403 | ❌ 403 | ✅ |
| 知识库统计/一致性 | ❌ | ✅ | ✅ |
| Agent 对话 | ✅ | ✅ | ✅ |
| Agent 会话/消息 | 仅自己 | 仅自己 | 仅自己 |
| 确认/取消 Pending Action | 仅自己会话 | 仅自己会话 | 仅自己会话 |
| 用户管理 | ❌ 403 | ❌ 403 | ✅ |
| 系统统计/审计 | ❌ 403 | ❌ 403 | ✅ |

实现位置：

- `auth/dependencies.py`：`require_roles`、`require_admin`、`require_support_or_admin`；
- `api/routes/tickets.py`：`_ensure_can_view` 与列表 owner 过滤；
- `agent/tools/ticket_tools.py`：工具层再次检查工单归属与流转角色；
- `agent/actions.py`：Pending Action 归属检查；
- `api/routes/knowledge.py`：上传/删除/重建使用 `require_admin`。

## 3. 数据归属

| 数据 | 归属字段 | 历史数据 |
|---|---|---|
| 工单 | `tickets.created_by_user_id` | 迁移前为 `NULL` |
| Agent 会话 | `agent_sessions.user_id` | 迁移前为 `NULL` |
| 审计事件 | `audit_events.actor_user_id` | 迁移前为 `NULL` |

历史工单不属于任何普通员工。EMPLOYEE 看不到 `NULL` 归属的工单；
`IT_SUPPORT` / `ADMIN` 可以查看。系统不会把历史工单“猜”给某个账号。

## 4. 身份注入

### 工单

`TicketCreate` 只接收标题、描述、分类、优先级。路由层调用：

```python
service.create_ticket(
    db,
    payload,
    requester_name=user.display_name,
    requester_department=user.department,
    created_by_user_id=user.user_id,
    actor_name=user.display_name,
)
```

请求体中出现 `requester_name` 等字段会因 `extra="forbid"` 返回 422。

### 评论

`CommentCreate` 只有 `content`；作者姓名、类型、用户 ID 由路由注入。

### 状态流转

`TransitionRequest` 只有目标状态与备注；操作人来自当前登录的
`IT_SUPPORT` / `ADMIN`。EMPLOYEE 在依赖层直接 403。

### Agent 工具

`ToolContext` 持有 `Principal`：

- `create_ticket` 工具 schema 删除 `requester_name` / `requester_department`；
- `add_ticket_comment` 工具 schema 删除作者字段；
- 写操作预览中的请求人/评论人来自 `Principal`，模型不能修改；
- `get_ticket` / `list_tickets` 对 EMPLOYEE 自动追加 owner 过滤；
- `transition_ticket` 在工具层拒绝 EMPLOYEE。

## 5. Agent 会话与待确认操作

- `agent_sessions.user_id` 记录会话所有者；
- `GET /agent/sessions` 只返回当前用户会话；
- `GET /agent/sessions/{id}` 与 `/messages` 对非所有者返回 404，
  避免通过 403/404 差异探测会话是否存在；
- `confirm` / `cancel` 先校验 Pending Action 所属会话的 `user_id`，
  非所有者同样得到 404，且不改变操作状态、不执行写操作；
- 重复确认仍由原有条件更新与 hash 校验保证幂等。

## 6. 角色变更即时生效

管理员修改角色或启用状态会递增 `token_version`：

- 旧 Token 下一次请求返回 401；
- 用户重新登录后获得新角色的权限；
- “最后一个有效管理员”不能被降级或禁用（409 `LAST_ADMIN_PROTECTED`），
  避免系统失去管理入口。

## 7. 测试覆盖

`tests/test_rbac.py` 与 `tests/test_ownership.py` 覆盖：

- EMPLOYEE 访问管理员接口 → 403；
- EMPLOYEE 查看/评论/审计他人工单 → 403；
- EMPLOYEE 流转工单 → 403，且状态保持 `NEW`；
- IT_SUPPORT 查看全部工单、流转成功，但不能管理用户；
- EMPLOYEE/IT_SUPPORT 上传知识 → 403；
- EMPLOYEE 可检索知识；
- 在有效签名 Token 中伪造 `role=ADMIN` 不被信任；
- 历史 `NULL` 归属工单对员工不可见；
- Agent 会话跨用户访问 → 404；
- 跨用户确认/取消 Pending Action → 404，工单数保持 0；
- 禁用账号或修改角色后旧 Token 立即 401。

## 8. 未实现

- 细粒度部门/团队授权；
- 工单转派、代理人、临时授权；
- 管理员操作二次确认或双人审批；
- 审计防篡改（当前审计表可被数据库管理员修改）。
