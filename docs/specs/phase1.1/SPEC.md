# 麦芽（Mera） Phase 1.1 本地账号认证工程规范

> 状态：Completed（SPEC、contracts、P01–P08 与完整交付门禁均已验收）
> 规范版本：0.5
> 适用阶段：Phase 1.1 — 用户注册、登录与退出登录
> 实施前置：Phase 1 已完成代码基线
> 仓库路线图：`docs/plans/overview.md`

## 1. 文档目的

本文档定义 麦芽（Mera） Phase 1.1 的产品范围、现有实体评审结论、认证架构、安全基线、跨层协议
边界与完成定义。Phase 1.1 在 Phase 1 已完成的 Conversation/Message 和 `user_id` 隔离之上，
把开发身份替换为统一的本地邮箱密码认证。

本文档不是可执行 Plan。实现必须同时消费已经冻结的：

1. `docs/contracts/phase1.1/` 中的 HTTP JSON、Cookie、CSRF、数据库、Redis 和错误协议。
2. `docs/contracts/phase1.1/adr-001-auth-primitives.md` 中的 Spike 结论与锁定版本行为。
3. `docs/plans/phase1.1/00-overview.md` 与按依赖顺序执行的 Plans。

## 2. 现状评审

### 2.1 User 实体

当前 `users` 表的基线字段及 Phase 1.1 变更如下：

| 字段 | 当前语义 | Phase 1.1 结论 |
| --- | --- | --- |
| `id` | BIGINT Identity 主键 | 保持不变，仍是所有用户资源的隔离 Key |
| `email` | nullable，注明“为正式认证预留” | 作为登录标识；注册用户必须非空且规范化后唯一，历史 NULL 行不可认证 |
| `display_name` | 非空展示名 | 注册时创建，不作为登录标识或授权依据 |
| `role` | `user` / `admin` | 保持不变；公开注册只能创建 `user` |
| `password_hash` | 当前不存在 | 新增 nullable 敏感列；注册用户非空，历史 NULL 行不可认证 |
| `status` | `normal` / `deleted` | 保持软删除语义；deleted 用户不得建立或继续使用会话 |
| 审计时间 | `created_at` / `updated_at` | 保持不变 |

`UserRecord` 当前包含 email，但 `CurrentUserResponse`/bootstrap 不返回 email。Phase 1.1 需要在当前用户
响应中增加 `email: string`；所有已认证用户必须具备非空 email 与 password hash。
密码哈希存在于 User ORM 的敏感列和统一 `UserRecord` 的 `SecretStr | None` 字段中，不得进入 API、日志、
Agent、Tool 或前端 Store；会话密钥也不得越过认证边界。

### 2.2 User 的关联实体

当前关系为：

```text
User 1 ── N Conversation
User 1 ── N Message
Conversation 1 ── N Message
```

- `conversations.user_id` 外键指向 `users.id`，删除策略为 `RESTRICT`。
- `messages.user_id` 冗余保存所有者，并与 `conversation_id` 一起用于显式隔离和索引。
- Conversation、Message Repository 和 Service 已要求显式传入 `user_id`；访问其他用户资源统一表现为
  `404`。
- `admin` 当前也没有跨用户读取权。Phase 1.1 不改变此规则。
- Redis Conversation Stream 按 Conversation 存储，但在读取 Redis 前先通过 PostgreSQL 校验当前用户所有权。
- 前端流式快照 Key 包含 `user_id + conversation_id`，退出登录时必须清理前一用户的全部快照。

Phase 1.1 只新增一种认证域关联实体：

```text
User 1 ── N AuthSession
```

密码列与 `AuthSession` 不得成为 Agent 上下文、Tool 参数或普通用户资源 API。

### 2.3 现有身份与装配边界

Phase 1 已提供 `BaseCurrentUserProvider`，业务 Router/Service 只消费当前 `UserRecord` 或 `user_id`。
这是正确的替换边界，应保留。

当前实现仍有以下 Phase 1.1 必须处理的开发身份假设：

- `ApplicationSettings` 强制 `dev_auth_enabled=true` 并禁止 staging/production 启动。
- `configure_http_api()` 只装配 `DevelopmentCurrentUserProvider`。
- Compose 启动时总会执行开发用户初始化。
- application lifespan 只对单个 `DEV_USER_ID` 执行遗留 Agent Loop 恢复。
- `/api/v1/bootstrap` 假设请求必然已有开发身份。
- 前端只有对话路由，没有匿名态、登录路由、注册路由或全局认证失败处理。

### 2.4 兼容性裁决

Phase 1.1 必须保持以下 Phase 1 冻结事实：

- User 仍是唯一租户边界，不新增 Workspace、Organization 或 Tenant。
- Conversation/Message 的 `user_id` 字段、Repository 过滤、404 防枚举语义保持不变。
- HTTP 实体 ID 继续使用十进制字符串。
- Agent Loop 仍属于 Conversation；登录、退出登录不得创建 Run/Execution 实体。
- 浏览器断开或用户退出登录不取消正在运行的 Agent Loop。用户再次登录后可从 PostgreSQL/Redis 恢复展示。
- 不再保留 development 自动身份模式；所有环境均使用注册、登录和 Redis Session 认证。
- 迁移前存在的 NULL email/hash User 只作为历史数据保留，不可建立或继续使用认证会话。

## 3. 目标、用户流程与范围

### 3.1 目标

Phase 1.1 交付以下闭环：

```text
匿名进入应用
  → 注册邮箱、显示名和密码
  → 服务端原子创建带密码哈希的 User
  → 创建服务端 AuthSession 并写入 HttpOnly Cookie
  → 进入对话工作区并只能访问自己的资源
  → 刷新页面后 Cookie 会话仍有效
  → 退出登录，服务端撤销当前会话并清除 Cookie
  → 受保护 API 与活动 SSE 不再接受该会话
  → 可使用同一账号重新登录
```

### 3.2 包含范围

- 邮箱、显示名、密码注册。
- 邮箱、密码登录。
- 仅退出当前会话。
- 服务端 Redis 管理的不透明 Cookie 会话。
- 会话绝对过期、空闲过期、撤销和受控 last-seen 刷新。
- 所有写请求的同源校验；认证会话写请求使用 session-bound CSRF token。
- `/login`、`/register` 页面与受保护路由守卫。
- 全局 `401` 处理、SSE 关闭、Pinia 清理和流式 sessionStorage 快照清理。
- 所有环境统一使用邮箱密码认证与正式的匿名/已认证状态机。
- 多用户启动恢复：扫描并修复所有遗留 `running` Conversation，而不是只处理开发用户。

### 3.3 非目标

- 登录/注册认证限流、客户端 IP/代理链识别和 `429 Retry-After`；本项目不按生产公网服务部署。

- 邮箱所有权验证、邮件发送。
- 忘记密码、重置密码、修改密码。
- MFA、Passkey/WebAuthn。
- OIDC、OAuth、SAML 或社交登录。
- Refresh Token、JWT、Bearer Token 或对第三方开放的 API Token。
- “记住我”、查看所有设备、退出所有会话。
- 修改邮箱、修改显示名、账号删除或账号恢复。
- 管理员后台、创建管理员或跨用户访问。
- CAPTCHA、设备指纹、风险评分和完整安全审计平台。
- 跨 Origin SPA/API 部署。Phase 1.1 只支持同源浏览器应用。

## 4. 已确认架构决策

### 4.1 使用服务端不透明会话，不使用 JWT

浏览器只持有密码学安全随机生成的不透明 session token。服务端只在 HttpOnly Cookie 中接收该 token，
并以 keyed digest 作为 Redis Session Key 的不可逆组成部分。选择该方案是因为：

- 当前是同源 SPA，不需要把授权声明分发给第三方服务。
- 退出登录必须可以立即撤销当前会话。
- User 状态和角色变化可以在每次请求时生效。
- 避免在 localStorage/sessionStorage 暴露 access/refresh token。

原始 session token 不得写入 PostgreSQL、Redis、日志、错误、Tracing、URL 或前端可读状态。

### 4.2 密码列保留在 User，由代码边界隔离

Phase 1.1 只有一种本地密码凭据，不为此创建独立 `password_credentials` 表。`password_hash` 直接作为
nullable 列加入 `users`；迁移需要兼容历史数据，但只有 email/hash 均非空的注册用户可以认证。

本 Phase 不为密码哈希增加认证专用 Record 或 Repository。ORM 随 User 正常加载该列，统一 `UserRecord` 使用
`SecretStr | None` 持有它，所有 User 查询和认证持久化均由 `UserRepository` 提供。外泄防护集中在外部边界：
Router response 必须通过独立 API schema/mapper逐字段构造，不得直接返回 ORM/UserRecord；测试必须证明
bootstrap、认证响应、OpenAPI、日志、错误和前端状态不出现 password_hash 或原始 PHC。

### 4.3 PostgreSQL 与 Redis 职责

- PostgreSQL 是 User（含密码哈希）、Conversation 和 Message 等永久业务数据的事实来源。
- Redis 保存带 TTL 的 AuthSession；AuthSession 是可丢失的登录状态，不是永久业务事实。
- Redis 数据丢失或重建可以使所有用户退出登录，但不得影响 User、Conversation 或 Message。
- Redis 不可用时，注册、登录和所有 session 鉴权失败关闭并返回稳定 `503 auth_service_unavailable`；不得
  静默绕过会话校验，也不得把基础设施故障伪装成 `401` 并清理浏览器状态。

### 4.4 CurrentUserProvider 替换方式

保留统一身份依赖，但生产实现必须从 Request Cookie 解析会话：

```text
Request
  → CurrentUserProvider
  → digest(cookie token)
  → RedisAuthSessionStore
  → 校验 Session Key 存在 + 未过期
  → 校验 user normal
  → UserRecord / AuthenticatedSessionContext
  → 现有业务 Service(user_id)
```

Router 不得直接访问 Redis Session Store；Conversation/Message/Agent Service 不得依赖 Cookie、FastAPI Request
或 Redis Session Record。需要 CSRF 或持续 SSE 鉴权的 HTTP 边界可以消费包含 `user_id`、内部
`session_key_digest` 和 CSRF 校验能力的 `AuthenticatedSessionContext`，但不得把它下传为新的业务租户模型。

## 5. 数据模型

Phase 1.1 只修改 PostgreSQL `users` 表，不新增 PostgreSQL Session 表。AuthSession 使用 Redis 存储并通过
TTL 自动清理。

### 5.1 users 变更

保留现有字段并新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `password_hash` | varchar(512) nullable | 完整 Argon2id PHC 字符串；后端 User 查询可加载，外部边界不得返回 |

数据库和应用约束：

- 注册用户的 `email` 由应用规范化后存储。
- 建立 normal 且 email 非空用户的大小写不敏感唯一索引：
  `UNIQUE lower(email) WHERE email IS NOT NULL AND status = 'normal'`。
- 现有 email 为 NULL 的历史用户无需回填，迁移必须向后兼容，但这些用户不可认证。
- 公开注册只写入 `role=user`；请求体不得接受 role/status/id。
- 注册 User 必须写入 email 和 password_hash；任一字段为 NULL 的历史 User 不得建立或继续使用 Session。
- ORM 将 `password_hash` 作为普通 nullable 列映射，`UserRecord` 使用 `SecretStr | None`；API 只能通过独立
  response mapper选择公开字段，不得直接序列化 ORM/UserRecord。

若 deleted 用户占用过某邮箱，新注册可以复用该邮箱，但绝不能继承旧 User 的 Conversation、Message、
Session；新注册必须创建新的 User ID。

### 5.2 Redis AuthSession

AuthSession 使用独立命名空间的 Redis Key：

```text
mera:auth:session:v1:<token_digest_hex>
```

`token_digest` 是服务端使用独立 secret 对原始 cookie token 计算的 HMAC-SHA-256；Redis 和日志都不得保存
原始 token。Value 必须经过稳定 Pydantic schema 编解码，至少包含：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | 十进制字符串 | Redis Value schema 版本，Phase 1.1 固定为 `1` |
| `user_id` | 十进制字符串 | Session 所属 User |
| `created_at` | UTC timestamp | Session 创建时间 |
| `last_seen_at` | UTC timestamp | 最近一次受控刷新时间 |
| `absolute_expires_at` | UTC timestamp | 无条件绝对过期时间 |

存储规则：

- 原始 session token 使用 CSPRNG 生成 256 bit，并编码为无 padding 的 base64url 字符串。
- CSRF token 不持久化；服务端以独立 CSRF secret 和原始 session token 确定性计算
  `base64url(HMAC-SHA-256("mera-csrf-v1\\0" || raw_session_token))`。session digest secret 与 CSRF secret
  必须分离且不得复用。
- 创建使用 `SET ... NX` 和初始 TTL；digest 碰撞不得覆盖已有 Session。
- Redis Key TTL 表示 idle expiry。刷新 TTL 时必须取 idle TTL 与 absolute expiry 剩余时间的较小值。
- authenticate/touch 使用原子 Lua Script 或等价 Redis 原子操作：Key 不存在或 absolute expiry 已到时失败；
  只有 Key 仍存在时才能更新 last_seen/TTL，绝不能重新创建已 logout 的 Key。
- logout 使用原子 `DEL`/Lua 删除当前 Key；删除即撤销，不保留 Session 审计记录。
- secret 轮换会改变 digest 并使全部现有 Session 失效，部署文档必须明确。
- Redis 重启、flush、故障恢复或 Key eviction 导致 Session 丢失时，结果是用户重新登录；这是允许的可用性
  降级，不得尝试从 Cookie 重建 Session。
- production-like 配置应为 Session 预留容量，并使用不会主动淘汰有效 Session 的 Redis 内存策略；写入失败返回
  `503`，不得创建无 TTL Session。

### 5.3 实体关系与删除语义

```text
User
 ├── N AuthSession
 ├── N Conversation
 └── N Message

Conversation
 └── N Message
```

- logout 只删除当前 Redis AuthSession，不修改 User、Conversation 或 Message。
- User 变为 deleted 后，即使 Redis Session 仍存在也必须鉴权失败，并 best-effort 删除该 Session Key。
- Phase 1.1 不提供 User 删除入口。
- idle-expired Session 由 Redis TTL 自动清理；absolute-expired Session 在原子鉴权操作中删除。

## 6. 注册与密码规则

### 6.1 注册输入

注册只接受：

```json
{
  "email": "user@example.com",
  "display_name": "麦芽（Mera） User",
  "password": "a long user supplied passphrase"
}
```

边界规则：

- Pydantic v2 schema 使用 `extra="forbid"`。
- email 去除首尾空白，经锁定版本的邮件地址解析器校验；域名规范化，唯一比较使用 `lower(email)`。
- display_name 去除首尾空白后长度为 1–200，不得用它推导权限。
- password 不 trim、不做 Unicode normalization、不要求大小写/数字/符号组合。
- password 长度为 8–32 Unicode code points；允许空格、Unicode 和粘贴；拒绝 NUL。
- 在执行昂贵哈希前完成请求大小、字段长度和 NUL 检查。

注册时先在有界密码哈希执行器中计算 Argon2id，再开启短数据库事务，创建带 email、password_hash 的 User
与 AuthSession。email 唯一冲突返回 `409 email_unavailable`，整个事务回滚。

### 6.2 密码存储

采用 Argon2id。最低参数不得低于 OWASP 当前基线：19 MiB memory、2 iterations、parallelism 1；
最终参数应通过目标部署环境 Spike 校准，并在配置校验中设置安全下限。PHC 字符串包含算法参数和随机 salt。

密码哈希/校验是同步 CPU/内存密集工作，必须通过明确的 PasswordHasher Port 隔离到有界执行器：

- 有全局并发上限、排队上限和超时。
- 不得在事件循环直接执行。
- 不得用无界 `to_thread`/executor 隐藏资源消耗。
- 超载或超时返回稳定 `503 auth_service_unavailable`，不得伪造成功。
- 成功登录发现参数过旧时可以在认证成功后 rehash；rehash 失败不得使正确密码变成登录失败。

用户名不存在、用户 deleted、password_hash 为 NULL 和密码错误必须执行等价的 dummy hash 校验路径，并统一返回
`401 invalid_credentials`，避免通过错误文案和显著时序差异枚举账号。

## 7. 会话、Cookie 与 CSRF

### 7.1 会话生命周期

注册成功和登录成功都创建全新 AuthSession；不得复用请求携带的旧 Cookie token。Phase 1.1 默认：

- idle TTL：12 小时。
- absolute TTL：7 天。
- last-seen 最多每 5 分钟刷新一次 Redis Value；每次合法活动仍可原子续期 idle TTL，但不得越过 absolute expiry。
- 不提供 remember-me。

TTL 必须可配置，但 staging/production 不得关闭 idle/absolute 过期，也不得把 absolute TTL 配置为小于
idle TTL。每次认证先比较服务端 UTC 时间；过期后即使 Cookie 仍存在也返回 `401 auth_required`。

### 7.2 Cookie

正式部署 Cookie 使用：

```text
__Host-mera_session=<opaque token>; Path=/; Secure; HttpOnly; SameSite=Strict
```

要求：

- 不设置 `Domain`，不在 URL 或响应 JSON 返回 session token。
- staging/production 的 `application.base_url` 必须为 HTTPS，Cookie 必须 Secure，并使用 `__Host-` 名称。
- development/local/test 可显式使用非 Secure 的 `mera_session` 名称；该配置不得通过生产校验。
- 登录/注册成功覆盖旧 麦芽（Mera） session Cookie，但只撤销本次请求中能合法解析出的旧会话。
- logout 和无效会话清理返回同路径、同 SameSite/Secure 属性且 `Max-Age=0` 的清除 Cookie。
- 所有包含 bootstrap、登录、注册响应的认证相关响应使用 `Cache-Control: no-store`。

### 7.3 CSRF 与同源策略

所有 POST/PUT/PATCH/DELETE API：

- 有请求正文时只接受 `application/json`；允许现有无正文 DELETE 和无正文 logout，但不得接受 simple form
  content types。
- 校验 `Sec-Fetch-Site`；cross-site 和不受信任的 same-site 写请求拒绝。
- 使用 `Origin`，缺失时回退 `Referer`，与服务端配置的 `application.base_url` 精确 Origin 比较；两者都缺失时失败关闭。
- 不启用 wildcard credentialed CORS；Phase 1.1 不允许跨 Origin 写请求。

注册和登录尚无认证 session，使用上述 Fetch Metadata + Origin/Referer + JSON 约束。已认证写请求在此基础上
还必须使用 synchronizer token：

- 登录/注册/bootstrap 响应在 JSON 中返回当前 session 的 `csrf_token`。
- 前端只在内存中保存 token，并通过 `X-CSRF-Token` 请求头发送。
- 服务端从当前原始 session token 和独立 CSRF secret 重新派生期望值，并使用恒定时间比较校验；Redis 不保存
  CSRF token 或其 digest。不得把 token 放入 Cookie、URL、日志或 Web Storage。
- logout、Conversation/Message 及未来所有已认证写接口都必须校验。
- CSRF 失败返回 `403 csrf_failed`，不得执行任何业务写入。

### 7.4 logout 与 SSE

`POST /api/v1/auth/logout` 原子删除当前 Redis AuthSession，然后清除 Cookie。重复 logout 或已失效
Cookie 对客户端表现为幂等 `204`，但有效 session 的请求必须先通过 CSRF 校验。

前端发起 logout 前先停止 EventSource；服务端 SSE 也必须在每次 Redis 续读/heartbeat 边界重新校验
AuthSession。session 被撤销、过期或 User deleted 后，活动 SSE 最迟在一个 heartbeat 周期内结束，且不得继续
发送新的用户数据。SSE heartbeat 和被动重校验不得刷新 `last_seen_at` 或延长 idle expiry。logout 不取消
Agent 后台任务。

## 8. 认证隐私

Phase 1.1 不实现登录/注册限流，也不解析客户端 IP 或代理转发链。安全日志允许记录 request ID、事件类型、
结果和内部 user ID；不得记录密码、
密码哈希、原始 cookie、CSRF token、完整 email、Authorization 或完整请求体。登录错误响应不得区分邮箱不存在、
用户 deleted、无密码凭据或密码错误。

## 9. HTTP API 契约边界

所有接口继续使用 `/api/v1` 和 Phase 1 统一 Error Envelope。精确 golden JSON 在 contracts 冻结。

### 9.1 认证接口

| 方法 | 路径 | 匿名可用 | 成功状态 | 说明 |
| --- | --- | --- | --- | --- |
| POST | `/api/v1/auth/register` | 是 | `201` | 创建带密码哈希的 User 与 Session |
| POST | `/api/v1/auth/login` | 是 | `200` | 校验密码并创建新 Session |
| POST | `/api/v1/auth/logout` | 否/幂等 | `204` | 撤销当前 Session 并清 Cookie |
| GET | `/api/v1/bootstrap` | 否 | `200` | 返回当前 User、CSRF token 与前端配置 |

注册/登录成功响应使用同一结构：

```json
{
  "user": {
    "id": "123",
    "email": "user@example.com",
    "display_name": "麦芽（Mera） User",
    "role": "user"
  },
  "csrf_token": "opaque-csrf-token",
  "config": {
    "max_message_length": 32768
  }
}
```

`GET /bootstrap` 使用相同结构，作为刷新后的 session 恢复入口。任何响应都不得包含 session Key/digest、
密码字段、Redis AuthSession 原始值或过期 Cookie 原值。

### 9.2 状态码与稳定错误

| 状态 | code | 场景 |
| --- | --- | --- |
| 401 | `auth_required` | 缺少、无效、撤销或过期 session；受保护资源统一使用 |
| 401 | `invalid_credentials` | 登录邮箱/密码组合无效 |
| 403 | `csrf_failed` | 同源或 CSRF 校验失败 |
| 409 | `email_unavailable` | 注册邮箱已被 normal 用户占用 |
| 422 | 现有 validation error | 请求结构、邮箱、显示名或密码规则无效 |
| 503 | `auth_service_unavailable` | 哈希执行器或 Redis Session 依赖不可安全工作 |

登录失败文案必须统一。`auth_required` 不得暴露 session 不存在、digest 不匹配、expired、revoked 或 User deleted
之间的差异。所有错误继续携带 request ID。

### 9.3 API 鉴权分类

- 匿名：health live/ready、register、login、SPA 静态资源。
- 已认证：bootstrap、Conversation、Message、SSE、logout。
- Swagger/OpenAPI 是否在 production 暴露由部署配置决定，但不得因文档页面绕过 API 鉴权。
- 不增加通过 header 选择任意 user 的测试/生产后门。

## 10. 后端模块与事务边界

建议新增/调整边界：

```text
backend/app/
  auth/
    contracts.py          # PasswordHasher、TokenGenerator、SessionStore Ports
    passwords.py          # Argon2id Adapter 与有界执行器
    sessions.py           # Redis Session、session digest、CSRF 派生与 cookie policy
  services/
    authentication.py     # register/login/logout/session authentication
  db/
    repositories/
      users.py             # 统一 User 查询、注册 insert 与密码 hash CAS
  api/v1/
    auth.py
```

依赖方向仍为 Router → AuthenticationService → Repository/Port → Adapter。Router 只负责 schema、Cookie
写入和 HTTP 错误映射；Service 不依赖 FastAPI Response；Repository 不做密码校验或 Cookie 解析。

关键事务：

- register：先完成有界 hash，在 PostgreSQL 事务中插入 User 并 flush 得到 ID，再以有界 Redis 调用创建
  Session，最后提交 User。Redis 创建失败则回滚 User；PostgreSQL commit 失败则 best-effort 删除 Redis Key。
  未返回给客户端的孤立 Key 无法被使用，并由 TTL 最终清理；不得宣称跨存储强原子事务。
- login：用统一 UserRecord 按规范化邮箱读取账号，事务外有界 verify，成功后新事务按 ID 复核 User 状态和
  password_hash 未变化，再创建 Redis Session，防止校验期间用户状态变化。
- logout：按 token digest 原子删除 Redis Key；成功或 Key 已不存在时都清 Cookie。
- authenticate：先原子读取/续期未过期 Redis Session，再从 PostgreSQL 加载 normal User；User 不可用时删除
  Session。续期不能延长 absolute expiry。

注册、登录、Cookie token 生成或 Redis Session 写入任一步失败都不得返回已认证成功。

## 11. 配置与启动

`auth` 配置组按职责嵌套，至少包含：

- `auth.secrets`：session digest secret 与 CSRF derivation secret（两个 SecretStr，必须相互分离）。
- `auth.cookie`：Cookie name/secure policy。
- `auth.session`：Redis Session namespace、idle/absolute TTL、last-seen 写入间隔与 operation timeout。
- `auth.password.argon2`：Argon2id 参数。
- `auth.password.executor`：哈希并发、排队和超时上限。

配置校验要求：

- staging/production 要求 HTTPS base URL、Secure `__Host-` Cookie 和非示例 secret。
- 所有环境都使用邮箱密码认证，不提供开发用户初始化命令或认证模式开关。
- Argon2 参数和 TTL 不得低于 SPEC 的安全下限。
- 任何环境都不得因缺少 auth 配置而回退到自动开发用户。

application lifespan 必须改为内部 `recover_all_users()` 或等价的全局恢复流程。它只能修复数据库中遗留的
running Conversation，不授予跨用户 HTTP 权限。

## 12. 前端方案

### 12.1 路由

| 路径 | 访问条件 | 行为 |
| --- | --- | --- |
| `/login` | 匿名 | 邮箱密码登录；已认证则跳转 `/` |
| `/register` | 匿名 | 注册；已认证则跳转 `/` |
| `/` | 已认证 | 现有工作区 |
| `/c/:conversationId` | 已认证 | 现有指定对话；跨用户仍由后端返回 404 |

Router guard 首次导航最多触发一次 bootstrap。`401 auth_required` 跳转 `/login`，可携带经过严格校验的站内
redirect；不得接受外部 URL、scheme-relative URL 或把认证字段放入 query。

### 12.2 Session Store 与 HTTP Client

sessionStore 增加明确状态：`unknown`、`anonymous`、`authenticated`，以及内存中的 `csrfToken`。

- bootstrap、login、register 成功时原子设置 User、Config、CSRF token。
- 所有已认证 unsafe 请求由统一 Http Client 注入 `X-CSRF-Token`。
- 收到 `401 auth_required` 时只执行一次全局失效流程：停止 EventSource、清空对话/消息/流状态、删除前一
  user 的所有 麦芽（Mera） sessionStorage 流式快照、清 sessionStore、跳转 login。
- logout 即使网络响应失败也不能伪造服务端已撤销；UI 应展示失败并允许重试。收到 `204` 后再完成本地匿名化。
- 不在 localStorage、sessionStorage、Pinia 持久化插件或 URL 保存密码、session token、CSRF token 或完整登录请求。

### 12.3 UI 与可访问性

- Login/Register 使用语义 `<form>`、明确 `<label>`、正确 `autocomplete`：email、current-password、new-password、name。
- 支持密码管理器和粘贴，不阻止 password 字段粘贴。
- 提交期间防重复提交，错误后保留非敏感 email/display name，但清理 password。
- 登录失败只展示统一文案；注册字段错误可按字段展示。
- logout 入口有可访问名称，进行中禁用重复触发。
- 不把认证状态只用颜色表达，焦点移动和错误关联满足现有可访问性规范。

## 13. 安全响应与浏览器基线

除 Phase 1 安全规则外，Phase 1.1 至少要求：

- 生产全站 HTTPS；部署文档要求 HSTS。
- 认证页面和响应使用 `Cache-Control: no-store`。
- 保持 DOMPurify；认证引入不能降低现有 CSP/XSS 防护能力。
- session cookie 使用 Secure、HttpOnly、SameSite=Strict、host-only。
- 不在 Web Storage 保存任何认证 token。
- 所有写 API 无论业务资源类型都执行同源策略；已认证写 API 再执行 CSRF token 校验。
- 所有受保护资源继续按当前 user ID 过滤，不因 admin role、email 或 Session 改变租户边界。
- Redis 不得暴露到公网；生产使用认证/ACL，跨不可信网络时使用 TLS。Session Value、Key digest 和 Lua 参数
  按敏感认证数据处理，不进入普通日志、错误或 Metrics label。
- Secret 只来自 Settings/deployment secret，不出现在 example config 的真实值中。

安全基线参考：

- [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [OWASP Authentication Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)
- [OWASP Session Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
- [OWASP CSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)

## 14. 测试与验证

### 14.1 后端单元测试

- email/display name/password parser 边界与 `extra=forbid`。
- Argon2 参数下限、dummy verify、rehash 和 secret 脱敏。
- session token 生成/digest、CSRF 派生/校验、过期、撤销与 Cookie policy。
- Origin/Referer、Fetch Metadata、content-type 和 CSRF 矩阵。
- 统一错误映射，不泄露用户存在性或 session 状态。
- password worker 并发、排队、超时使用 event/barrier，不用固定 sleep 证明顺序。

### 14.2 PostgreSQL 集成测试

- 迁移升级/降级和现有 NULL-email 历史 User 兼容；此类 User 的 Session 必须失败关闭。
- `lower(email)` normal partial unique 在并发注册下只产生一个完整账号。
- 注册 User 必须持久化非空 password_hash；Redis Session 创建失败会回滚注册 User。
- UserRepository 查询返回统一 UserRecord，其 password_hash 使用 SecretStr；API response、OpenAPI、日志、
  错误和前端状态不包含 password_hash 或原始 PHC。
- PostgreSQL commit 失败后的 Redis Session 补偿删除与孤立 Key 安全性。
- 多用户 startup recovery 修复所有 running Conversation，且 HTTP 隔离仍成立。

### 14.3 Redis 集成测试

- AuthSession 创建使用 NX 和 TTL，idle/absolute expiry、touch、logout 与 User deleted 组合正确。
- 并发 touch/logout 不会重新创建或复活已撤销 Session。
- Redis flush/Key eviction 表现为重新登录，Redis 连接故障表现为 `503` 而不是错误的 `401`。
- Redis 故障时 register/login/session authenticate 全部失败关闭。
- Session Key/Value 不含原始 token、cookie 或 CSRF token。

### 14.4 前端 Vitest

- 外部 auth/bootstrap JSON 从 unknown 运行时校验，未知字段拒绝。
- public/protected route guard、首次 bootstrap 去重和安全 redirect。
- login/register/logout 状态转换、重复提交和错误路径。
- unsafe 请求统一注入 CSRF；匿名登录/注册不注入旧 token。
- 全局 401 停止 EventSource、清 Pinia 和当前用户全部流式快照。
- logout 失败不伪造 anonymous，成功后不残留敏感状态。

### 14.5 Playwright E2E

至少覆盖：

1. 新用户注册后进入工作区并创建 Conversation。
2. 刷新页面仍保持登录。
3. logout 后返回 login，旧受保护请求为 401，旧 SSE 在一个 heartbeat 内结束。
4. 使用同一账号重新登录后可看到原 Conversation。
5. 两个用户互相不能读取 Conversation/Message/SSE。
6. 错误密码、重复 email 和 CSRF 缺失有稳定 UI/HTTP 行为。
7. Cookie 属性在 production-like HTTPS 测试配置中正确。

统一回归命令保持：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```

认证 E2E 不得访问真实 LLM，继续使用 Fake/Scripted 模型。

## 15. Contracts/ADR 冻结 Gate

任何实现 Plan 开始前，Phase 1.1 contracts 必须冻结：

1. register/login/bootstrap 的完整 JSON golden、logout 204 和 Error Envelope。
2. Cookie 名称、属性、清除方式及 local HTTP/production HTTPS 差异。
3. CSRF header、Origin/Referer/Fetch Metadata 决策矩阵。
4. User email 规范化、唯一冲突和 deleted email 复用语义。
5. `users` 密码列、普通/认证投影边界、迁移与 downgrade。
6. 锁定 Argon2 库的 PHC 输出、verify/rehash/error 行为及有界执行器容量。
7. Redis Session Key schema、Lua/原子算法、Key HMAC 与容量策略。
8. session idle/absolute expiry、last-seen 刷新、跨存储注册补偿和并发 logout 裁决。
9. SSE 在 session 撤销/过期后的关闭事件与最大延迟。
10. 前端认证状态机、401 single-flight 清理和安全 redirect fixture。

若 Spike 证明某项在锁定依赖下不可实现，必须先修订本 SPEC/ADR，不能在实现代码中创建第二套协议。

## 16. 完成定义

只有同时满足以下条件，Phase 1.1 才算完成：

- 用户可用合法 email、display name 和符合规则的密码注册；公开请求不能创建 admin。
- 密码仅以满足安全参数的 Argon2id PHC hash 存储；统一 UserRecord 以 SecretStr 持有 password_hash，且该字段
  不能进入 API、日志、错误或前端状态。
- 并发重复 email 注册只有一个账号成功；跨存储失败不会产生可被客户端使用的孤立 Session。
- 用户可登录、刷新保持会话、退出当前会话并重新登录。
- session token 只存在于正确属性的 HttpOnly Cookie，Redis Key 仅使用 keyed digest，Web Storage 无认证 token。
- Redis TTL 正确执行 idle/absolute expiry，logout 原子删除当前 Key；连接故障返回 503，Session 数据丢失只
  导致重新登录且不影响永久业务数据。
- logout 后旧 Cookie 不能访问 bootstrap、Conversation、Message 或新建 SSE；已有 SSE 在一个 heartbeat 内结束。
- 所有已认证写请求执行 session-bound CSRF 校验，匿名 auth 写请求执行同源与 JSON 防护。
- 无效登录不通过错误文案或明显不同的密码校验路径暴露账号状态。
- 多用户数据隔离继续通过，admin 不获得隐式跨用户权限。
- 所有环境只使用邮箱密码认证；无有效 Session 时必须进入匿名登录流程，不得自动授予开发身份。
- startup recovery 不再依赖单个 DEV_USER_ID，可修复全部用户的遗留 Agent Loop。
- 前端具备可访问的 login/register/logout 流程、受保护路由和全局认证失效清理。
- Phase 1 相关后端、前端、SSE、Agent 和 E2E 回归无退化。
- contracts、Plans、测试结果、交接和仓库 overview 状态均已更新。

## 17. 明确留给后续 Phase 的能力

Phase 1.1 完成后，以下需求仍必须通过新的 SPEC/ADR 扩展，不能在本 Phase 顺手预埋：

- 邮箱验证和投递基础设施。
- 密码修改/重置及“修改密码后撤销其他 session”策略。
- MFA、Passkey、恢复码。
- OIDC/OAuth 账号绑定与回调 CSRF/state/nonce。
- 管理员用户管理与 RBAC。
- 用户自助删除、数据保留与合规审计。
- 多设备 session 管理、logout-all 和安全通知。

## 18. 受控修订

### 2026-08-15：删除 development 自动认证模式

- 删除 `auth.mode`、`dev_auth_enabled`、`dev_user_id`、开发用户初始化命令和 bootstrap 自动签发会话。
- bootstrap、认证响应和前端配置删除 `auth_mode`；认证 UI 与退出入口不再按模式隐藏。
- local HTTP Cookie 统一使用 `mera_session`；旧 `mera_dev_session` 不再被读取，从而使既有开发会话自然失效。
- 数据库 nullable 字段与历史 User 行保持不变，不新增迁移、不删除旧数据；email/hash 任一为 NULL 的 User 不可认证。

### 2026-08-15：删除常见密码黑名单

- 删除 vendored 常见/泄露密码列表、供应链校验、加载和 exact-match 拒绝逻辑。
- 密码仍执行长度与 NUL 检查，并使用既有 Argon2id 参数哈希。

### 2026-08-15：密码长度调整为 8–32

- 注册和登录请求的密码统一限制为 8–32 Unicode code points。
- 前端输入属性、提示文案、后端 schema 与 PasswordPolicy 使用同一边界。

### 2026-08-15：阶段编号调整为 Phase 1.1

- 本地账号认证阶段由 Phase 1.5 重命名为 Phase 1.1，并同步 SPEC、contracts、Plans、路线图及相关项目标识。
- 本次修订只调整阶段编号和文档命名空间，不改变认证范围、协议、实现或完成状态。
- 已执行的 Alembic revision `20260809_0002_phase15_auth` 保持不变，避免改写数据库身份；镜像标识统一使用 Phase 1.1 命名。
