# Phase 1.1 认证裁决

> 状态：Frozen for implementation
>
> 日期：2026-08-09

## D01：账号凭据属于 User

- `users.password_hash` 是 nullable 敏感列，不创建 `password_credentials` 表。
- 注册用户必须同时具备 email/hash；历史 NULL email/hash User 保留但不可认证。
- 不定义 `UserAuthRecord` 或 `UserAuthRepository`；`UserRecord` 以 `SecretStr | None` 持有 hash，所有查询和
  注册/CAS 持久化统一由 `UserRepository` 提供。API 必须通过独立 response mapper逐字段构造且不得返回 hash。
- 不增加 `password_changed_at`。Phase 1.1 没有改密、重置、全会话撤销或“密码修改后失效”需求。

## D02：AuthSession 只在 Redis

- PostgreSQL 是永久 User/Conversation/Message 的事实来源；Redis Session 是可丢失的限时登录状态。
- Redis 丢失 Session 的唯一后果是重新登录。Redis 故障返回 `503 auth_service_unavailable`，不能绕过认证或伪装成 `401`。
- 不建 `auth_sessions` 表，不承诺 Session 审计、设备列表或灾后恢复。

## D03：两个 secret 两种用途

- session digest secret：把原始 cookie token 转为 Redis key digest。
- CSRF derivation secret：从原始 session token 派生前端可读 CSRF token。
- 两者都是独立、至少 32 byte 的高熵 secret，不得相等或复用。任一 secret 轮换会使现有会话失效或无法通过 CSRF；作为“全员退出”部署操作记录。

## D04：CSRF 不进入 Redis

- session token 为 32 个随机 byte；CSRF token 是独立 secret 对该 token 的确定性 HMAC 派生结果。
- bootstrap 可以从 HttpOnly cookie 所含 token 重新派生同一 CSRF token；Redis 无需保存明文或 digest。
- 服务端使用 `hmac.compare_digest` 比较请求值。token 只存在于成功响应 JSON 与前端内存，不进入 Cookie、URL 或 Web Storage。

## D05：会话活动分主动与被动

- 普通受保护 HTTP 请求执行 active touch：校验会话，并在安全原子操作中续 idle TTL；`last_seen_at` 每 5 分钟最多写一次。
- SSE heartbeat/revalidation 执行 passive check：只校验，不更新 Value、不延长 TTL。
- Redis 服务器时间是 TTL/absolute expiry 的裁决时间，避免应用实例时钟漂移。

## D06：所有环境统一使用密码认证

- 不定义 `auth.mode`，不提供开发用户初始化或 bootstrap 自动 Session。
- 所有环境都通过 register/login 建立 Redis Session；无有效 Session 的 bootstrap 返回 `401 auth_required`。
- 历史开发 Session 通过新的 local Cookie 名称失效；即使 Redis Key 仍存在，NULL email/hash User 也会被认证边界拒绝并撤销 Session。

## D07：注册跨 PostgreSQL/Redis 的解耦提交与失败补偿（2026-12-05 F10 受控修订）

注册顺序固定为：hash → 短 PostgreSQL 事务 insert + commit → 事务外 Redis create（不删除 `old_token`）→ 成功后 best-effort 删除 `old_token` → 写响应 Cookie。PostgreSQL 事务内不再持锁等待外部 Redis 网络 I/O，避免 Redis 抖动级联拖垮数据库连接池，同时确保失败时不会不可逆销毁用户原有有效会话。若 DB 提交后 Redis 故障，返回 `503 auth_service_unavailable`（用户账号已落库，客户端可直接登录或重试）；未返回的孤立随机 token 由 TTL 自动清理。

## D08：登录持锁校验、再签发并 best-effort 撤销旧会话（2026-12-05 F10 受控修订）

- 第一次认证投影读取后在事务外 verify；verify 成功后，以短 PostgreSQL 事务 `lock_normal_by_id` 锁定用户行，复核 `status=normal` 且 `password_hash` 未变化；若需要 rehash，在当前短事务内完成 compare-and-swap（若 CAS 失配说明凭据并发变更，立即拒绝登录返回 `401 invalid_credentials`），随后立即提交并释放数据库连接。
- 提交完成后在事务外调用 Redis 创建新 Session（不提前删除 `old_token`）；新 Session 创建成功后再 best-effort `revoke(old_token)`。若新 Session 创建超时/失败，保留原有效会话并返回 `503`。

## D09：登录枚举防护

邮箱不存在、deleted、hash 为 NULL、PHC 损坏和密码错误都执行一次 Argon2 verify 路径，并统一返回 `401 invalid_credentials`。缺失账号使用冻结 dummy PHC。PHC 损坏视为无效凭据并记录不含 email/hash 的安全告警。

## D12：401 与 503 对前端含义不同

- 任一受保护请求 `401 auth_required`：单飞触发登出清理、关闭 SSE、清前一用户内存及其全部快照，并跳转安全 login redirect。
- `503 auth_service_unavailable`：保留本地 session/user 状态，不跳转、不清快照，允许重试。
- logout 发生网络/503 失败时同样保留状态；只有服务端确认 `204` 或全局 `401` 才完成本地清理。

## D13：退出登录的幂等边界

- 无/不可解析/已过期 cookie，在同源校验通过后返回 `204` 并清 Cookie，不要求 CSRF。
- 存在有效 Session 时必须先校验 CSRF；失败返回 `403`，不删除 Session、不清 Cookie。
- CSRF 合法时删除当前 Session，返回 `204` 并清 Cookie。

## D14：同源部署与 Cookie

- Phase 1.1 只支持 SPA/API 同 Origin；不增加 credentialed CORS。
- production cookie 固定 `__Host-mera_session; Path=/; Secure; HttpOnly; SameSite=Strict`，无 Domain、Max-Age、Expires。
- local HTTP 使用 `mera_session` 且仅去掉 Secure；清除必须镜像原属性并追加 `Max-Age=0` 与 epoch `Expires`。

## D15：multi-user 恢复不等于管理员权限

lifespan 的遗留 running Conversation 恢复改为扫描所有用户，但只修复内部状态。HTTP Repository/Service 仍按当前 `user_id` 隔离，admin 也无跨用户读取权。
