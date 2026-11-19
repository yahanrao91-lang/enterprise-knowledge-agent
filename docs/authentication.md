# 认证设计（第四阶段）

## 1. 目标与边界

第四阶段为本地演示环境增加账号、登录和 JWT。设计目标：

- 密码只以 Argon2id 哈希保存；
- JWT 只承载身份标识，不承载可信角色；
- 每次请求都从数据库重新读取账号状态、角色与 `token_version`；
- 退出登录、改密、角色变更、禁用账号后，旧 Token 立即失效；
- 用户名不存在与密码错误返回相同错误，降低枚举与时间侧信道；
- 密钥缺失或过短时认证功能直接拒绝服务，而不是使用默认密钥。

本实现是**本地演示级**认证，不是经过安全审计的生产身份系统。

## 2. 用户表

迁移 `0004_users_and_ownership` 创建 `users`：

| 字段 | 说明 |
|---|---|
| `id` | 主键 |
| `username` | 唯一、索引、小写存储，3–32 位 `[A-Za-z0-9_.-]` |
| `display_name` | 对外显示名，也是工单请求人/评论人来源 |
| `department` | 部门，工单请求部门来源 |
| `role` | `EMPLOYEE` / `IT_SUPPORT` / `ADMIN` |
| `password_hash` | Argon2id 哈希 |
| `is_active` | 是否允许登录 |
| `token_version` | 撤销版本号 |
| `last_login_at` | 最近成功登录时间 |
| `created_at` / `updated_at` | 时间戳 |

`tickets.created_by_user_id`、`agent_sessions.user_id`、`audit_events.actor_user_id`
均为可空外键：迁移前的历史行保持 `NULL`，不伪造归属。

## 3. 密码

使用 `pwdlib` 的 Argon2id：

```text
$argon2id$v=19$m=65536,t=3,p=4$...
```

策略：

- 长度 12–128 位；
- 不设置默认密码、不生成弱口令；
- 创建账号只能由管理员 API 或交互式 `scripts/create_user.py` 完成；
- 登录失败、改密失败不会把密码写入日志或审计详情；
- 用户名不存在时也执行一次 dummy Argon2 校验，避免明显的时间差。

## 4. JWT

配置项：

```dotenv
JWT_SECRET_KEY=            # 至少 32 字符，必须自行生成
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=30
```

生成方式：

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Payload：

```json
{
  "sub": "1",
  "username": "admin",
  "ver": 0,
  "iat": 1760000000,
  "exp": 1760001800
}
```

- **不包含角色。** 即使攻击者能构造额外的 `role` 声明，服务端也不会读取；
- 校验必须包含 `sub`、`exp`、`iat`、`ver`；
- 算法固定为配置值，解码时 `algorithms=[...]` 明确限定，拒绝 `none` 与算法混淆；
- 密钥为空或长度不足 32 时抛出 `AUTH_NOT_CONFIGURED`，HTTP 503。

## 5. 每次请求的身份解析

`get_current_user_model`：

1. 从 `Authorization: Bearer <token>` 读取 Token；
2. 校验签名、算法与过期时间；
3. 按 `sub` 从数据库读取用户；
4. 用户不存在 → `INVALID_TOKEN`；
5. `is_active=false` → `ACCOUNT_DISABLED`；
6. `token_version` 与 Token 中的 `ver` 不一致 → `INVALID_TOKEN`；
7. 用数据库中的角色构造 `Principal`，供 RBAC 与业务层使用。

因此角色或状态变更不需要等待 Token 过期。

## 6. 撤销

以下操作会递增 `token_version`：

- `POST /api/v1/auth/logout`
- `POST /api/v1/auth/change-password`
- 管理员修改用户角色
- 管理员启用/禁用账号

旧 Token 在下一次请求时立即失败。修改显示名或部门不会撤销 Token。

## 7. 登录限流

进程内固定窗口限流，键为 `客户端 IP + 小写用户名`：

| 配置 | 默认 |
|---|---|
| `AUTH_LOGIN_MAX_ATTEMPTS` | 5 |
| `AUTH_LOGIN_WINDOW_SECONDS` | 300 |
| `AUTH_LOGIN_LOCK_SECONDS` | 300 |

达到上限返回 HTTP 429、`LOGIN_RATE_LIMITED` 与 `Retry-After`。
锁定期间即使密码正确也会拒绝。

限制：进程内状态，多进程/多实例部署时不共享；生产环境应改用 Redis 等共享存储。

## 8. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/auth/login` | 登录，返回短期 JWT 与用户信息 |
| GET | `/api/v1/auth/me` | 当前用户 |
| POST | `/api/v1/auth/change-password` | 修改密码，返回新 Token |
| POST | `/api/v1/auth/logout` | 递增 `token_version` |

管理员接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/admin/users` | 分页用户列表 |
| POST | `/api/v1/admin/users` | 创建账号 |
| PATCH | `/api/v1/admin/users/{id}` | 修改角色/状态/资料 |

所有响应都不会返回 `password_hash`、JWT Secret 或 API Key。

## 9. 创建账号

推荐交互式脚本：

```bash
.venv/Scripts/python.exe scripts/create_user.py
```

脚本使用 `getpass`，密码不回显，最少 12 位，用户名冲突会拒绝。
不要通过命令行参数或环境变量传递明文密码。

## 10. 安全边界

- 前端隐藏按钮不是授权；所有权限在后端依赖与业务层强制检查；
- JWT 在前端只存于 `st.session_state`，不写 Cookie、不写文件；
- 本地演示环境使用 HTTP；生产必须启用 TLS；
- 登录审计写入 `USER_LOGIN` / `USER_LOGIN_FAILED`，不记录密码；
- 没有实现密码找回、MFA、OIDC/LDAP、CSRF Token 或密钥轮换；
  接入企业身份系统时应替换本模块，而不是在演示实现上叠加。
