# 数据库迁移说明

第二阶段引入 Alembic，用来在不删除第一阶段数据的前提下新增知识库表；
第三阶段继续用增量迁移新增 Agent 表；第四阶段新增用户表与数据归属列。
本文记录迁移策略、执行方式、验证结果和回退边界。

## 一、为什么不能直接 `create_all`

第一阶段使用 `Base.metadata.create_all` 建表。如果第二阶段直接删除 `data/app.db`
再重建，会丢失 8 条演示工单、评论和审计记录。因此引入 Alembic，并把已有数据库
登记为基线，再增量添加 `documents` 与 `document_chunks`。

## 二、迁移版本

| 版本 | 内容 |
|---|---|
| `0001` | 第一阶段基线：`tickets`、`ticket_comments`、`audit_events` 及索引 |
| `0002` | 知识库：`documents`、`document_chunks` 及索引、外键、唯一约束 |
| `0003` | Agent：`agent_sessions`、`agent_messages`、`agent_tool_calls`、`pending_agent_actions` 及索引 |
| `0004` | 账号与归属：`users` 表；`tickets.created_by_user_id`、`agent_sessions.user_id`、`audit_events.actor_user_id` 可空外键与索引 |

当前本地数据库已升级到 `0004`。

## 三、遗留数据库的安全升级

`upgrade_database()` 的执行逻辑：

1. 确保 SQLite 父目录存在。
2. 检查 `alembic_version` 是否存在。
3. 如果数据库非空且没有版本表：
   - 只允许恰好包含三张第一阶段表；
   - 逐表检查关键列是否齐全；
   - 出现未知表或缺少列时**拒绝自动 stamp**，要求人工确认。
4. 校验通过后 `alembic stamp 0001`。
5. 执行 `alembic upgrade head`，依次应用 `0002`、`0003`、`0004`。

整个过程只执行 `CREATE TABLE` / `CREATE INDEX` / `ALTER TABLE ADD COLUMN`，
不删除、不重建、不清空既有表。

### 0004 的 SQLite 处理

SQLite 不支持通过 `ALTER TABLE` 添加带外键的约束。直接使用 Alembic
`add_column` + `ForeignKey` 会抛出 `NotImplementedError`；批量重建表又可能在
`PRAGMA foreign_keys=ON` 时级联删除数据。因此 `0004` 使用原生 SQLite DDL：

```sql
ALTER TABLE tickets ADD COLUMN created_by_user_id INTEGER
  REFERENCES users(id) ON DELETE SET NULL;
```

新增列全部可空，历史行保持 `NULL`，不伪造归属。

## 四、执行命令

```powershell
# 升级到最新版本，并打印表、版本和数据量
python scripts/migrate_db.py

# 应用启动时也会自动执行 upgrade_database()
uvicorn enterprise_knowledge_agent.api.main:app --reload
```

也可以在项目根目录直接使用 Alembic：

```powershell
.\.venv\Scripts\alembic current
.\.venv\Scripts\alembic upgrade head
```

> `alembic.ini` 有意保持纯 ASCII。Windows 中文系统下 Alembic 会用本地编码读取该文件，
> 写入中文注释可能导致 `UnicodeDecodeError`。

## 五、全新数据库

空数据库没有表时，`upgrade_database()` 不会走 stamp 分支，直接从 `0001` 升级到
`0004`，创建全部十一张表（含 `alembic_version`）。测试 `tests/test_migrations.py`
覆盖了这一场景。

## 六、验证结果

第三阶段迁移前已备份：

```text
data/backups/app_pre_phase3_20261119_153038.db
```

迁移后实际检查：

| 项目 | 结果 |
|---|---|
| `alembic_version` | `0003` |
| 表 | `agent_messages`、`agent_sessions`、`agent_tool_calls`、`alembic_version`、`audit_events`、`document_chunks`、`documents`、`pending_agent_actions`、`ticket_comments`、`tickets` |
| 工单 | 8 条，未变化 |
| 评论 | 6 条，未变化 |
| 审计事件 | 24 条，未变化 |
| 知识文档 | 28 条，未变化 |
| 文本块 | 183 条，未变化 |
| 四张 Agent 表 | 创建成功，初始为空 |

随后通过 API 复核：`GET /api/v1/tickets` 仍返回数据，知识库检索返回
`[KB-1001#chunk-0000]`，全部回归测试通过。

## 七、知识库表结构

### `documents`

关键字段：

- `document_code`：业务编号，唯一；
- `original_filename` / `stored_filename`：原始名与 UUID 磁盘名；
- `storage_path`：项目内相对路径，唯一；
- `content_sha256`：内容哈希，唯一，用于去重；
- `category` / `department`：筛选元数据，**不是权限**；
- `status`：`PENDING` / `INDEXING` / `READY` / `FAILED`；
- `chunk_count` / `char_count`：索引统计；
- `indexed_at`：最近成功索引时间。

### `document_chunks`

- `document_id` 外键，`ON DELETE CASCADE`；
- `chunk_uid` 唯一，格式 `doc-{document_id}-chunk-{index:04d}`；
- `(document_id, chunk_index)` 唯一；
- `heading`、`page_number`、`start_offset`、`end_offset` 保留定位信息。

## 八、Agent 表结构（第三阶段）

`0003` 新增：

- `agent_sessions`：UUID 会话、请求人、状态；
- `agent_messages`：USER / ASSISTANT / TOOL / SYSTEM 消息与 kind；
- `agent_tool_calls`：轮次、工具名、参数、读写标记、状态、结果、错误；
- `pending_agent_actions`：UUID、载荷、SHA-256 hash、预览、状态、TTL、执行结果。

`agent_messages`、`agent_tool_calls`、`pending_agent_actions` 均通过外键关联会话，
删除会话时级联删除；不会级联删除已创建的工单、评论或审计。

## 九、回退

`0002` 的 `downgrade()` 删除知识库两张表；`0003` 的 `downgrade()` 删除四张
Agent 表。执行前必须确认：

1. 不再需要知识文档、chunk 和向量元数据；
2. Chroma 与上传文件会变成孤儿，需要一并清理；
3. 删除 Agent 表会丢失会话、工具审计和待确认操作；
4. 第一阶段三张表不受影响，但删除操作不可逆。

本阶段未在真实数据库上执行降级，也不会自动降级。生产环境应先备份再人工操作。

## 十、已知边界

- SQLite 的 DDL 不是完全事务化；迁移中断后应检查 `alembic_version` 与实际表结构。
- Alembic 使用 batch 模式兼容 SQLite 的 ALTER 限制。
- 迁移只负责 SQLite 结构，不负责 Chroma、原始文件或模型缓存的版本。
- 跨 SQLite 与 Chroma 的数据一致性由 `KnowledgeService` 与 `integrity` 接口处理，
  不由 Alembic 保证。

## 十一、0004 账号表与本地验证

`0004` 新增 `users`：

- `username` 小写唯一索引；
- `display_name`、`department`；
- `role`：`EMPLOYEE` / `IT_SUPPORT` / `ADMIN`；
- `password_hash`：Argon2id；
- `is_active`、`token_version`；
- `last_login_at`、`created_at`、`updated_at`。

归属列：

- `tickets.created_by_user_id` → `users.id`，`ON DELETE SET NULL`；
- `agent_sessions.user_id` → `users.id`，`ON DELETE SET NULL`；
- `audit_events.actor_user_id` → `users.id`，`ON DELETE SET NULL`。

### 备份与结果

迁移真实 `data/app.db` 前备份到：

```text
data/backups/app-pre-phase4-20261119-162034.db
```

执行 `alembic upgrade head` 后实测：

| 项目 | 迁移前 | 迁移后 |
|---|---|---|
| 版本 | `0003` | `0004` |
| tickets | 8 | 8 |
| ticket_comments | 6 | 6 |
| audit_events | 24 | 24 |
| documents | 28 | 28 |
| document_chunks | 183 | 183 |
| users | 不存在 | 0（等待管理员创建） |

迁移没有删除或重建既有表；历史工单的 `created_by_user_id` 为 `NULL`。
`users` 为空是预期状态，第一个管理员必须通过 `scripts/create_user.py` 创建。

> 迁移完成后做启动验证时，一次未登录访问产生 1 条
> `USER_LOGIN_FAILED` 审计，因此当前 `audit_events` 为 25 条；
> 其余计数不变。没有创建账号、工单或评论，也没有删除数据。
