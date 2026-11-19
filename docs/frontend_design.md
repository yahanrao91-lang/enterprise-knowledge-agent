# Streamlit 前端设计（第四阶段）

## 1. 架构

```text
浏览器
  │  Streamlit WebSocket
  ▼
frontend/app.py
  │  HTTPX（Bearer JWT）
  ▼
FastAPI /api/v1
  │
  ├── SQLite（工单、用户、审计、Agent 状态）
  └── Chroma + BM25（知识检索）
```

前端**不导入** SQLAlchemy、Chroma、Embedding 或业务 Service，
不直接读写 `data/app.db`，也不直接访问向量库。
所有数据与权限判断都经过 FastAPI。

JWT 只保存在 `st.session_state`：

- 不写 Cookie；
- 不写本地文件；
- 不写日志；
- 页面刷新后若会话状态仍在可继续使用；服务端 401 时立即清除本地 Token。

## 2. 文件结构

```text
frontend/
├── app.py                       # 入口：登录门禁、角色导航
├── api_client.py                # 唯一 HTTP 客户端
├── auth.py                      # 登录、改密、退出
├── state.py                     # session_state 与错误处理
├── theme.py                     # 配色、CSS、状态徽章、文案映射
├── components/
│   ├── sidebar.py               # 品牌与当前用户
│   ├── citations.py             # 知识来源卡片
│   ├── pending_action.py        # 待确认写操作卡片
│   ├── tool_events.py           # 工具调用时间线
│   └── ticket_card.py           # 工单摘要与详情
└── views/
    ├── assistant.py             # AI 助手（默认页）
    ├── my_tickets.py            # 我的工单 / 工单总览
    ├── ticket_management.py     # 工单管理（支持/管理员）
    ├── knowledge_management.py  # 知识库管理（管理员）
    └── admin_dashboard.py       # 管理员看板
```

登录不是独立 `st.Page`，而是 `app.py` 的未认证分支；认证后展示五个业务页，
其中“我的工单”与“AI 助手”是所有角色可见，其余按角色追加。

## 3. 页面

### 登录

- 左侧品牌与能力说明，右侧登录卡片；
- 用户名/密码错误统一提示；
- 429 显示剩余锁定秒数；
- 503 提示服务端未配置 `JWT_SECRET_KEY`；
- 登录成功后清空旧会话状态并进入默认页。

### AI 助手（视觉中心）

- 顶部深色渐变 Hero；
- 左栏最近会话列表，可新建对话、加载历史；
- 主栏聊天流：用户消息与助手消息使用不同头像；
- 每条助手消息下方按层次展示：
  1. **知识来源**折叠区：citation、标题、文件名、片段号、原文；
  2. **工具调用**折叠区：工具名、状态、错误；
  3. 若存在待确认操作，显示状态提示；
- 当前活动的 Pending Action 以琥珀色确认卡片展示字段预览，
  提供“确认执行”与“取消操作”两个显式按钮；
- 确认/取消后才调用后端，成功后把结果追加到对话；
- 模型文本无法触发确认，前端也不会根据文本自动点击。

### 我的工单

- 员工：创建工单、按状态/优先级筛选、分页、查看详情；
- IT 支持/管理员：同一页面显示全部工单，并标注请求人；
- 表单不包含请求人/部门字段，由后端按登录身份填充。

### 工单管理

- 仅 IT 支持/管理员；
- 全量工单筛选、详情、添加评论；
- 按当前状态展示可流转目标按钮，后端状态机最终校验；
- 处理备注可选。

### 知识库管理

- 仅管理员；
- 统计指标、上传（TXT/Markdown/DOCX/PDF）、文档列表；
- 删除前必须勾选确认；
- 检索预览使用与 Agent 相同的混合检索；
- 一致性检查展示 SQLite/Chroma 计数与异常。

### 管理员看板

- 用户、有效用户、工单、文档、Agent 会话指标；
- 工单状态分布与用户角色分布柱状图；
- Agent/JWT/向量索引运行状态；
- 用户列表编辑角色与启用状态、创建账号；
- 审计事件表格。

## 4. API 客户端

`ApiClient` 使用 `httpx.Client`：

- 基础地址默认 `http://127.0.0.1:8000/api/v1`，可用 `EKA_API_BASE_URL` 覆盖；
- 认证请求自动附加 `Authorization: Bearer ...`；
- 解析统一信封 `{success, data, error, meta}`；
- 4xx/5xx 转换为 `ApiError(status_code, code, message, details)`；
- 401 时自动清除本地 Token；
- 网络异常转换为 `NETWORK_ERROR`，不泄露 Token；
- 上传使用 multipart，Agent 对话/确认使用更长超时；
- 默认 `trust_env=False`，不读取系统 HTTP 代理，避免本机 `127.0.0.1`
  请求被代理转发（已在实际启动中遇到 502 并修正）。

`tests/test_frontend_api_client.py` 使用 `httpx.MockTransport` 验证请求头、
路径、错误映射、401 清理、确认/取消、上传与检索请求，不需要启动 Streamlit。

## 5. 视觉规范

| 角色 | 颜色 |
|---|---|
| 主背景 | `#F5F7FB` |
| 深色导航/品牌 | `#0F172A` |
| 主色 | `#4F46E5` |
| 成功 | `#059669` |
| 警告 | `#B45309` |
| 危险 | `#DC2626` |

- 统一圆角 12–20px、轻阴影、细边框；
- 状态徽章使用浅底+深字，不只靠颜色区分，同时显示中文标签；
- 关键数字用指标卡；不使用双 Y 轴；
- 主操作按钮为靛蓝色，危险操作需二次勾选或确认卡片；
- 移动端窄屏下 Hero 与布局自动收缩。

## 6. 启动

```bash
# 后端
.venv/Scripts/python.exe -m uvicorn enterprise_knowledge_agent.api.main:app \
  --host 127.0.0.1 --port 8000

# 前端（另开终端）
.venv/Scripts/python.exe -m streamlit run frontend/app.py --server.port 8501
```

前端可以在 `DEEPSEEK_API_KEY` 为空时启动；AI 对话会显示“模型未配置”，
工单、知识库与用户管理页面仍可使用。

## 7. 限制

- Streamlit 是无状态脚本模型，聊天历史保存在浏览器会话中；
  刷新或新开标签页后需要重新从“最近会话”加载；
- 没有 WebSocket 流式输出，Agent 回复为一次性返回；
- 没有移动端专用布局；
- 适合内网演示，不应直接暴露到公网；
- 前端隐藏页面不构成授权，权限始终由后端强制。
