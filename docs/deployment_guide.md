# 本地部署与运行指南（第四阶段）

本指南描述如何在单机 Windows / Linux 环境运行演示系统。
这是**本地演示部署**，不是生产级部署方案。

## 1. 环境

- Python 3.13
- Windows 11 或 Linux
- CPU 可运行 BGE-small-zh-v1.5
- 可选：DeepSeek API Key（不配置时 AI 对话不可用，其余功能正常）

## 2. 安装

```bash
python -m venv .venv
# Windows
.venv/Scripts/activate
# Linux
source .venv/bin/activate

pip install -e ".[dev]"
```

如本机已有 `.venv`，不要删除重建；升级依赖即可。

## 3. 配置

复制示例（已有 `.env` 时不要覆盖）：

```bash
cp .env.example .env
```

必须设置：

```dotenv
JWT_SECRET_KEY=<至少 32 字符的随机值>
```

生成：

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

不要把真实密钥写入 README、日志、截图或 Git。

可选：

```dotenv
DEEPSEEK_API_KEY=
DEEPSEEK_MODEL=deepseek-flash
EKA_API_BASE_URL=http://127.0.0.1:8000/api/v1
```

## 4. 数据库迁移

先备份：

```bash
python -c "import shutil; shutil.copy2('data/app.db', 'data/backups/app-pre-phase4-manual.db')"
```

再升级：

```bash
python scripts/migrate_db.py
# 或
alembic upgrade head
```

迁移 `0004` 只新增 `users` 表与三个可空归属列，不删除旧数据。
升级后应仍保持原有工单/评论/审计/文档/文本块数量。

## 5. 创建第一个账号

```bash
python scripts/create_user.py
```

要求：

- 用户名 3–32 位字母、数字、点、下划线或横线；
- 显示名与部门不能为空；
- 角色可选员工、IT 支持、管理员；
- 密码使用 `getpass` 输入，至少 12 位，不回显。

创建后即可登录 Streamlit。不要使用 `admin/123456` 之类弱口令。

## 6. 启动后端

```bash
python -m uvicorn enterprise_knowledge_agent.api.main:app \
  --host 127.0.0.1 --port 8000
```

开发时可加 `--reload`。健康检查：

```bash
curl http://127.0.0.1:8000/api/v1/health
```

## 7. 启动前端

另开终端：

```bash
python -m streamlit run frontend/app.py \
  --server.address 127.0.0.1 --server.port 8501
```

访问 `http://127.0.0.1:8501`。

前端只通过 HTTPX 访问 FastAPI；如果后端地址不同，设置：

```dotenv
EKA_API_BASE_URL=http://<host>:<port>/api/v1
```

## 8. 首次使用建议

1. 管理员登录，进入“管理员看板”创建员工与 IT 支持账号；
2. 员工登录，在“AI 助手”提问，检查来源引用；
3. 让助手创建工单，核对预览后点击确认；
4. IT 支持登录，在“工单管理”查看并流转；
5. 管理员在“知识库管理”上传文档并运行检索预览；
6. 检查审计事件是否记录登录、用户、工单、Agent、知识库操作。

## 9. 测试与检查

```bash
pytest
ruff check src tests scripts frontend
```

普通 pytest 不会调用真实 DeepSeek：测试环境会清空 `DEEPSEEK_API_KEY`。
真实模型验证请单独运行：

```bash
python scripts/check_agent_deepseek.py
python scripts/real_agent_e2e_tempdb.py
```

这两个脚本使用临时数据库，不写入 `data/app.db`。

## 10. 常见问题

### 登录返回 503 `AUTH_NOT_CONFIGURED`

`JWT_SECRET_KEY` 缺失或短于 32 字符。生成新值写入 `.env` 后重启后端。

### 登录返回 429

触发登录限流。等待 `Retry-After` 秒，或重启后端清空进程内计数。
不要通过删除账号绕过。

### 前端提示无法连接后端

确认 Uvicorn 已启动、端口一致、`EKA_API_BASE_URL` 路径包含 `/api/v1`。

如果系统设置了 HTTP 代理，`httpx` 可能把 `127.0.0.1` 请求转发给代理并
得到 502。前端客户端默认 `trust_env=False` 以规避该问题；如确需代理，
在 `ApiClient(..., trust_env=True)` 中显式开启并正确配置 `NO_PROXY`。

### 旧 Token 突然 401

退出、改密、角色变更、账号禁用都会递增 `token_version`。重新登录即可。

### Agent 显示“模型未配置”

`DEEPSEEK_API_KEY` 为空。配置后重启后端；前端无需重启。

### 知识库检索不可用

确认本地 BGE 模型文件存在、Chroma 目录可写，并查看后端日志中的
`vector_error` / `index_error`。系统会显式标记降级，不会伪造检索结果。

## 11. 生产化差距

当前实现**不能直接作为生产系统**：

- 单机 SQLite，未做并发与备份编排；
- 登录限流为进程内状态；
- 没有 TLS、反向代理、CSRF、MFA、OIDC/LDAP；
- 审计表没有防篡改；
- Streamlit 未做多副本会话与权限网关；
- 未做容器化、监控、告警、SLA 与容量评估；
- 模型输出质量只做了小样本 smoke test。

生产部署应替换身份系统、数据库与部署架构，并完成安全评审。
