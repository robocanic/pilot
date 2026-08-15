# Phase 1.1 PostgreSQL 契约

> 状态：Frozen for implementation

## 1. Migration

建议 revision ID：`20260809_0002_phase15_auth`，`down_revision` 必须指向实施时现有唯一 head；禁止凭文档猜测后创建分叉 head。

### Upgrade 顺序

1. 增加 `users.password_hash VARCHAR(512) NULL`，不设置 server default。
2. 以只返回重复组数量的 SQL preflight 检查：`status='normal' AND email IS NOT NULL` 中是否存在重复 `lower(email)`。
3. 若重复组数大于 0，migration 明确失败；错误只含计数，不打印 email。
4. 创建 partial unique expression index：

```sql
CREATE UNIQUE INDEX uq_users_normal_email_ci
ON users (lower(email))
WHERE email IS NOT NULL AND status = 'normal';
```

不 backfill 历史 NULL email/hash User，不把 email/hash 改为全表 NOT NULL。数据库不增加 Session 表和 `password_changed_at`。

### Downgrade 顺序

1. `DROP INDEX uq_users_normal_email_ci`。
2. `ALTER TABLE users DROP COLUMN password_hash`。

生产 downgrade 会不可逆丢失密码 hash，执行者必须预先确认；Plan/代码不得自动执行 downgrade。

## 2. ORM 与领域记录

- ORM `User.password_hash` 映射 `Mapped[str | None]` 并随 User 正常加载；不再建立认证专用 ORM 投影。
- `UserRecord` 统一包含 `password_hash: SecretStr | None`。历史 User 可以为 `None`，注册 User 必须非空；认证边界拒绝 NULL email/hash。
- 不定义 `UserAuthRecord`；密码哈希的内部可见性不再通过额外 Record 类型隔离。
- Router response 必须使用独立的显式 API schema/mapper逐字段构造，禁止直接返回 ORM 或 `UserRecord`。
- 原始 PHC 字符串不得进入 API、Agent、Tool、日志参数、异常文本或前端状态；测试必须直接证明这些外部边界。

## 3. Repository 协议

所有 User 查询和认证持久化统一由 `UserRepository` 提供，不定义 `UserAuthRepository`：

```text
get_normal_by_id(user_id) -> UserRecord | None
get_normal_by_normalized_email(normalized_email) -> UserRecord | None
create_registered_user(normalized_email, display_name, password_hash) -> UserRecord
compare_and_swap_password_hash(user_id, expected_hash, replacement_hash) -> bool
```

精确语义：

- email 查询谓词为 `status='normal' AND lower(email)=lower(:normalized_email)`；返回 0/1 行。
- public register 强制 role=`user`、status=`normal`，不能接受客户端 role/status/id/timestamps。
- `create_registered_user` 必须依赖数据库 unique index 裁决并把对应 `IntegrityError` 映射为内部 `EmailUnavailable`；不得先查后插作为唯一并发保护。
- auth-state recheck 使用 `get_normal_by_id` 重新读取统一 `UserRecord`；Service 将 deleted、NULL email/hash
  统一裁决为无效凭据，不泄露具体原因。
- CAS 更新谓词至少包含 `id`、`status='normal'` 和 exact expected hash；只允许更新 `password_hash`/`updated_at`。

## 4. 事务状态机

### Register

```text
hash outside transaction
→ BEGIN
→ INSERT user
→ FLUSH (obtain id and unique verdict)
→ Redis create/rotate session with bounded timeout
→ COMMIT
→ issue Cookie + response
```

- Redis 失败：rollback User；不返回 Cookie。
- commit 失败：rollback/best effort，使用已知 digest best-effort `DEL` Redis key；不返回 Cookie。
- response 写失败：Session/User 已创建是允许结果，客户端可随后重新登录。

### Login

```text
read UserRecord by normalized email
→ verify or dummy verify outside transaction
→ BEGIN
→ re-read auth state
→ require normal and exact same PHC
→ Redis create/rotate session
→ optional CAS rehash
→ COMMIT
→ issue Cookie + response
```

第二次读取不一致统一按 `invalid_credentials`；已创建 Redis key必须补偿删除。不要在持有数据库 transaction 时执行 Argon2 verify。

### Authenticate

Redis active/passive 校验后，从 PostgreSQL 读取 normal `UserRecord`。不存在/deleted 或 email/hash 任一为 NULL 时 best-effort 删除 Redis Session 并返回 `auth_required`。普通资源查询仍以该 User ID 作为租户边界。

## 5. 邮箱复用与软删除

partial unique index允许 deleted User 的邮箱被新 User 复用。新注册一定产生新 User ID，不能恢复旧实体、Conversation、Message 或 Session。未来若引入状态恢复，必须先修订本契约，因为恢复可能与新 normal User 冲突。

## 6. 真实 PostgreSQL 验证

至少证明：

- migration upgrade/downgrade schema（downgrade 只在隔离测试库）。
- normal email 大小写并发唯一；deleted email 可复用；历史 NULL email 可共存但不可认证。
- UserRepository 的 ID/email 查询均返回包含 `SecretStr | None` 的统一 UserRecord，repr 不出现原始 PHC。
- bootstrap、auth response、OpenAPI、日志与错误响应均不出现 password_hash 或原始 PHC。
- register 冲突映射稳定且错误/日志不含 email/hash。
- CAS 在 hash/status 变化时返回 false。
