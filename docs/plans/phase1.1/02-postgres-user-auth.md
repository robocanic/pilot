# Phase 1.1 / Plan 02：PostgreSQL User 认证持久化

## 状态与依赖

- 状态：`completed`
- 前置：P01 completed，auth models/import paths已交接。
- 可与 P03、P06 并行；不得与其他 migration/`db/**`修改并行。

## 独占路径

```text
backend/app/db/entities.py
backend/app/db/models/user.py
backend/app/db/models/__init__.py
backend/app/db/repositories/users.py
backend/app/db/repositories/mappers.py
backend/app/db/repositories/__init__.py
backend/app/db/migrations/versions/20260809_0002_phase15_auth.py
backend/tests/unit/db/**
backend/tests/integration/db/**
```

不修改 auth adapter、Service、Router、main、前端、依赖或 Compose。

## 冻结输入

- `database.md` 全文，尤其 partial unique index、统一 UserRecord/Repository、CAS和事务原语。
- `decisions.md` D01/D07/D08/D09。
- 现有 User/Conversation/Message隔离与软删除保持不变。

## 交付物

1. 唯一线性 Alembic revision；upgrade preflight、nullable hash、partial unique lower(email) index和downgrade。
2. ORM正常加载 nullable hash；统一 `UserRecord` 以 `SecretStr | None` 持有该字段。
3. 所有 User 查询、注册 insert 和 hash CAS 统一由 `UserRepository` 实现，不增加认证专用 Record/Repository。
4. 注册 insert/flush、normal auth lookup/recheck、CAS rehash所需事务方法。
5. 真实 PostgreSQL migration、并发唯一和 Repository测试。

## 实施步骤

1. 检查 Alembic当前唯一 head，revision的 down_revision必须由仓库实际值确定。
2. migration先加列，再以不泄露email的计数 preflight，最后建 exact partial index。
3. 更新 ORM 和统一 UserRecord mapper；password_hash 在后端内部以 SecretStr 表示。
4. 复用现有 User enums/audit mapper，不增加认证专用 record。
5. 实现查询/insert/CAS，数据库 unique constraint是并发裁决点。
6. 扩展真实DB fixture：fresh upgrade、现有Phase1库upgrade、隔离库downgrade、并发大小写冲突、deleted复用、NULL dev user。
7. 测试 repr、API、OpenAPI、错误和日志不出现原始 PHC，response mapper不声明 password_hash。
8. 运行验证，交接revision和Repository API。

## 禁止项

- 不建 Session/credential表，不加 `password_changed_at`。
- 不把 email/hash全表设NOT NULL，不backfill dev user。
- 不物理删除User，不改变Conversation/Message FK/404语义。
- 不在Repository做密码验证、Redis或HTTP映射。
- 不用“先查email”替代唯一索引。

## Targeted 验证

```text
uv run pytest backend/tests/unit/db backend/tests/integration/db -q
uv run ruff check backend/app/db backend/tests/unit/db backend/tests/integration/db
uv run mypy backend/app
```

必须在真实 PostgreSQL运行。至少证明 migration无多head、index predicate/expression准确、normal大小写冲突、deleted复用、统一 UserRecord 使用 SecretStr、API 不返回 hash、CAS失败不覆写。

## 验收与交接

- 报告 revision/down_revision、升级/降级结果、生产preflight行为。
- 冻结 Repository方法签名和 transaction ownership；P04不得重写 SQL。
- 若发现已有重复normal email，仅报告重复组数并阻塞迁移，不打印值或自动合并账号。

## 实施交接（2026-08-09）

- 新增线性 revision `20260809_0002_phase15_auth`，`down_revision=20260726_0001`；Alembic确认唯一head。
- `User.password_hash` 为 nullable 普通映射；统一 `UserRecord.password_hash` 使用 `SecretStr | None`。
- `UserRepository` 统一实现 ID/email lookup、registered insert 与 hash CAS；不定义 `UserAuthRecord` 或
  `UserAuthRepository`，unique violation只按精确constraint name映射。
- 真实PostgreSQL targeted suite：22项（含单独并发大小写注册）全部通过；Ruff与全后端mypy通过。

### 受控修订（2026-08-15）

- 按产品裁决移除认证专用 Record/Repository 与 deferred/raiseload；密码 hash 随 User 正常加载。
- 外泄安全边界改由 `SecretStr`、显式 API response mapper及 API/OpenAPI/错误测试共同保证。
- 修订后 PostgreSQL/认证 targeted suite 29项通过，Ruff与全后端mypy通过。
