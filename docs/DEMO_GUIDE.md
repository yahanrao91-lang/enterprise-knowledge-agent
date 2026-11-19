# 演示指南

> 目标：在**不接触正式演示数据库**的前提下，启动一套可登录、可对话、可建单、可截图的环境。
> 适用于作品集演示、录制与截图复现。

## 1. 隔离原则

`scripts/create_demo_env.py` 只做三件事：复制、生成、写入 `.demo/`。

| 操作 | 是否影响正式数据 |
|---|---|
| 复制 `data/app.db` | 否（只读源库） |
| 复制 `data/chroma`、`data/knowledge` | 否 |
| 在副本中创建 `demo_admin` | 否 |
| 写入 `.demo/jwt_secret.txt`、`.demo/credentials.txt` | 否 |
| 演示期间的对话、工单、审计 | 只写 `.demo/data/app.db` |
| `--force` 重建 | 只删除 `.demo/` |

`.demo/` 已加入 `.gitignore`。演示账号的密码由 `secrets.token_urlsafe(15)` 生成，
**不写入 README、不提交 Git、不应出现在截图中**。

## 2. 前置条件

- 已完成 [README 快速开始](../README.md#快速开始) 的安装与 `.env` 配置；
- `data/app.db` 已迁移到 `0004`，且已导入示例知识；
- `data/models/bge-small-zh-v1.5` 权重存在；
- 若需要真实 AI 对话，`.env` 中已配置可用的 `DEEPSEEK_API_KEY`。

## 3. 创建演示环境

```powershell
python scripts/create_demo_env.py
```

输出示例（数字以当时数据库为准）：

```text
演示环境已创建：...\.demo
演示账号：demo_admin（密码见 ...\.demo\credentials.txt）
演示数据：{'tickets': 8, 'ticket_comments': 6, 'audit_events': 26,
          'documents': 28, 'document_chunks': 183, 'users': 1}
```

脚本同时把副本中 `documents.storage_path` 的前缀改写为 `.demo/...`，
保证“一致性检查”指向副本内的真实文件，而不是正式目录。

如需重建：

```powershell
python scripts/create_demo_env.py --force
```

`--force` 只清理 `.demo/`，不会删除 `data/`。

## 4. 启动演示服务

生成的脚本使用 8020 / 8520 端口，避免与开发环境（8000 / 8501）冲突。

```powershell
# 终端 1
powershell -ExecutionPolicy Bypass -File .demo/start_backend.ps1

# 终端 2
powershell -ExecutionPolicy Bypass -File .demo/start_frontend.ps1
```

访问 <http://127.0.0.1:8520>，使用 `.demo/credentials.txt` 中的账号登录。

### 如果 PowerShell 脚本无法执行

直接在项目根目录设置环境变量后启动（以 Git Bash 为例，路径按实际项目位置替换）：

```bash
DATABASE_URL="sqlite:///D:/path/to/project/.demo/data/app.db" \
CHROMA_DIR="D:/path/to/project/.demo/data/chroma" \
KNOWLEDGE_DIR="D:/path/to/project/.demo/data/knowledge" \
KNOWLEDGE_UPLOAD_DIR="D:/path/to/project/.demo/data/knowledge/uploads" \
JWT_SECRET_KEY="$(cat .demo/jwt_secret.txt)" \
ENVIRONMENT=demo LOG_TO_FILE=false \
.venv/Scripts/python.exe -m uvicorn enterprise_knowledge_agent.api.main:app \
  --host 127.0.0.1 --port 8020
```

```bash
EKA_API_BASE_URL=http://127.0.0.1:8020/api/v1 \
.venv/Scripts/python.exe -m streamlit run frontend/app.py \
  --server.address 127.0.0.1 --server.port 8520 --server.headless true
```

> 路径必须写成 `D:/...` 或 `sqlite:///D:/...` 形式，不要使用 Git Bash 的 `$(pwd)`，
> 它在部分环境下会生成 `D:\d\...` 的错误路径。

## 5. 演示脚本

建议按以下顺序演示，与截图一一对应：

| 步骤 | 页面 | 操作 | 说明 |
|---|---|---|---|
| 1 | 登录 | 输入演示账号 | 不展示密码输入内容 |
| 2 | AI 助手 | 问“VPN 连接时一直提示连接超时怎么办？请给出排查步骤。” | 模型调用 `search_knowledge` |
| 3 | AI 助手 | 展开“知识来源 · N 条” | 展示引用文本块 |
| 4 | AI 助手 | 要求创建工单 | 出现“待确认写操作”，**不要点确认**（演示后取消） |
| 5 | 工单管理 | 选择工单查看详情 | 展示状态与评论 |
| 6 | 知识库管理 | 切换到“文档列表” | 28 篇文档 / 183 文本块 |
| 7 | 管理员看板 | 查看统计与一致性 | 向量索引一致性应为“正常” |

截图存档在 [docs/screenshots/](screenshots/)，全部来自上述真实界面。

## 6. 演示数据说明

副本创建时的基线（与正式库一致）：

| 表 | 数量 |
|---|---|
| tickets | 8 |
| ticket_comments | 6 |
| audit_events | 26（复制时包含 1 条历史登录失败审计） |
| documents | 28 |
| document_chunks | 183 |
| users | 1（`demo_admin`） |

演示过程中产生的会话、消息、工具调用、待确认操作与审计**只写入副本**。
如果希望每次演示都从同一状态开始，重新执行 `--force` 即可。

## 7. 常见问题

### 7.1 登录返回 503 `AUTH_NOT_CONFIGURED`

`JWT_SECRET_KEY` 未设置或少于 32 字符。检查 `.demo/jwt_secret.txt` 是否存在，
以及启动后端时是否正确注入。

### 7.2 AI 对话返回 502 `AGENT_PROVIDER_ERROR`

提示“无法连接模型服务”。常见原因：

- 本机网络到 DeepSeek 暂时不可达；
- 后端进程长时间运行后连接池异常。

处理：重试一次；仍失败则重启演示后端。该错误不会写入工单或产生副作用。

### 7.3 页面显示旧代码（改了前端但没生效）

Streamlit 会缓存页面字节码。修改 `frontend/` 后请**重启前端进程**，
而不是只刷新浏览器。

### 7.4 一致性检查显示“异常”

确认是否使用了旧版演示副本：

- 新脚本会把副本的 `storage_path` 改写为 `.demo/...`；
- 若使用旧副本，可执行 `python scripts/create_demo_env.py --force` 重建。

### 7.5 端口被占用

8020 / 8520 被占用时，修改 `.demo/start_*.ps1` 中的端口，
并同步修改前端脚本里的 `EKA_API_BASE_URL`。

## 8. 演示结束后的清理

```powershell
# 停止两个终端中的 uvicorn / streamlit（Ctrl+C）
# 可选：删除整个演示环境
Remove-Item -Recurse -Force .demo
```

正式库 `data/app.db`、正式 Chroma 与知识文件在整个过程中不会被修改。
