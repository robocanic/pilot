# Phase 1 / Plan 03：PostgreSQL 模型、迁移与 Repository

## 状态

- 状态：`pending`
- 实施角色：单一 subagent
- 依据：仓库根目录 `SPEC.md` 和已完成的 Plan 01
- 完成后更新为：`completed`，并在交接说明中记录 migration revision、Repository 契约和验证结果

## 依赖

- Plan 01 已完成，且以下契约已冻结：
  - Python/SQLAlchemy/asyncpg/Alembic 版本；
  - Settings 导入路径和 `database.url`；
  - 后端包布局；
  - pytest 配置和 PostgreSQL Compose 服务。
- Plan 02 已完成并通过 Review：
  - `PersistedMessage`、Agent 执行上下文和公开 ID 边界已冻结；
  - HTTP/SSE golden fixtures 对 Message 字段的要求已冻结；
  - 本 Plan 只实现数据库层，不复制 P02 的 DTO 或 Protocol。
- 必须可启动真实 PostgreSQL。
- 不依赖 Plan 04、Redis Stream、LangChain Agent 实现或前端实现。

## 可并行项

- 可与不修改 `backend/app/db/**`、Alembic 和数据库测试 fixture 的前端工作并行。
- 在 Plan 01 完成后，可与 Plan 02 并行。
- Plan 04 可以先编写纯 Schema 和 Fake Repository 单元测试，但只有本 Plan 冻结 Repository 接口并通过迁移验收后，才允许开始真实 HTTP/Service 集成。
- Phase 1 内只能有一个 subagent 修改 Alembic，禁止并行产生多个 migration head。

## 独占路径

```text
alembic.ini
backend/app/db/**
backend/tests/integration/db/**
backend/tests/unit/db/**
```

如 Alembic 配置根据 Plan 01 布局位于 `backend/alembic.ini`，则以该唯一位置替换根目录 `alembic.ini`，不得同时保留两套。

本 Plan 不修改：

```text
backend/app/main.py
backend/app/api/**
backend/app/schemas/**
backend/app/services/**
pyproject.toml
uv.lock
compose.yaml
SPEC.md
```

若发现缺失依赖，停止并向主任务报告，由 Plan 01 所有者统一处理，不能自行修改共享依赖。

## 目标

为 Phase 1 建立 PostgreSQL 唯一事实来源：

- User、Conversation、Message 三个业务模型；
- 统一 BIGINT Identity 主键、审计字段和软删除语义；
- 原生 PostgreSQL Enum、JSONB、索引和约束；
- 可重复执行的 Alembic 迁移；
- 强制 `user_id` 隔离且默认排除 deleted 的 Repository；
- 支撑 Conversation CRUD、Message 幂等提交、严格消息顺序、并发 Agent Loop 和启动修复所需的事务原语。

本 Plan 只提供数据库能力，不实现 HTTP 或 Agent Loop。

## 输入与冻结契约

### 通用数据库契约

- 所有时间使用 UTC `timestamptz`。
- 所有实体主键使用 PostgreSQL `BIGINT GENERATED ALWAYS AS IDENTITY`。
- 所有实体外键使用 `BIGINT`。
- 所有 ORM Model 继承同一个公共 Mixin：

| 字段 | 数据库类型 | 约束 |
| --- | --- | --- |
| `status` | 原生 `record_status` enum | `normal` / `deleted`，非空，默认 `normal` |
| `created_at` | `timestamptz` | 非空，数据库当前时间默认值 |
| `updated_at` | `timestamptz` | 非空，数据库当前时间默认值 |

- `status` 只表示软删除，不表达 Agent 或 Message 状态。
- 所有普通 Repository 查询默认只读取 `status=normal`。
- 任何更新和软删除必须显式刷新 `updated_at`。
- 禁止物理删除。

### User

字段：

```text
id                BIGINT Identity PK
email             varchar nullable
display_name      varchar not null
role              user_role enum: user/admin
status            record_status
created_at        timestamptz
updated_at        timestamptz
```

规则：

- Admin 在 Phase 1 不产生跨用户读取特权。
- 开发用户初始化必须幂等；重复运行不创建重复用户。
- `DEV_USER_ID` 对应固定 BIGINT 用户；如何显式插入 Identity 值必须通过 PostgreSQL 合法语法完成并测试。

### Conversation

字段：

```text
id                   BIGINT Identity PK
user_id              BIGINT FK users.id
title                varchar not null
agent_status         agent_status enum: idle/running/failed
last_error_code      varchar nullable
last_error_message   text nullable
agent_started_at     timestamptz nullable
agent_finished_at    timestamptz nullable
status               record_status
created_at           timestamptz
updated_at           timestamptz
```

至少创建索引：

```text
conversations(user_id, status, updated_at desc)
```

### Message

字段：

```text
id                   BIGINT Identity PK
user_id              BIGINT FK users.id
conversation_id      BIGINT FK conversations.id
sequence_no          BIGINT not null
role                 message_role enum: user/assistant/tool
content              jsonb nullable
tool_calls           jsonb nullable
tool_call_id          varchar nullable
request_message_id   BIGINT FK messages.id nullable
client_message_id    uuid nullable
provider_state       jsonb nullable
metadata             jsonb not null default {}
status               record_status
created_at           timestamptz
updated_at           timestamptz
```

索引与唯一约束：

- `(conversation_id, sequence_no)` 唯一。
- `(user_id, conversation_id, status, sequence_no)`。
- `(user_id, conversation_id, request_message_id, sequence_no)`。
- `(user_id, conversation_id, client_message_id)` 在 `client_message_id IS NOT NULL` 时唯一。
- role 为 tool 时，`(conversation_id, tool_call_id)` 必须保证一个 Tool Call 最多一条 Tool Message。

角色约束：

- user：`content`、`client_message_id` 非空；`tool_calls`、`tool_call_id`、`request_message_id`、`provider_state` 为空。
- assistant：`request_message_id` 非空；`client_message_id`、`tool_call_id` 为空；`content`、`tool_calls` 至少一个非空；允许 `provider_state`。
- tool：`request_message_id`、`tool_call_id`、`content` 非空；`client_message_id`、`tool_calls`、`provider_state` 为空。
- 跨行规则“`request_message_id` 指向同一 Conversation 的 user Message”由 Service 在事务中校验，Repository 必须提供所需查询原语，不得伪装成普通 CHECK Constraint。
- SSE delta、临时 assistant 占位和技术 Run 不进入 Message 表。

### Message 内容契约

- Phase 1 的 `content` 使用 JSON string，但列保留 JSONB 以支持未来 content parts。
- `tool_calls` 保存完整 OpenAI Chat Completions Function Tool Call 数组。
- `provider_state` 是服务端私有字段，Repository 可以读写，但不得出现在 HTTP/SSE/日志。
- `metadata` 默认空 JSON object；不应存储密钥、原始异常堆栈或无必要的 Provider 原始响应。

### Repository 契约

所有面向业务的 Repository 方法都必须显式接收 `user_id`；“按资源 ID 查询后再在 Service 判断 owner”不合格。

至少提供以下能力，具体 Python 命名可以遵循现有代码风格，但语义必须保持：

```text
UserRepository
  get_normal_by_id(user_id)
  lock_normal_by_id(user_id)
  ensure_dev_user(...)

ConversationRepository
  create_for_user(user_id, ...)
  get_normal_for_user(user_id, conversation_id)
  lock_normal_for_user(user_id, conversation_id)
  list_normal_for_user(user_id, cursor, limit)
  count_running_for_user(user_id)
  update_title(...)
  mark_running(...)
  mark_idle(...)
  mark_failed(...)
  soft_delete_with_messages(...)

MessageRepository
  get_normal_for_user(user_id, conversation_id, message_id)
  find_user_by_client_message_id(user_id, conversation_id, client_message_id)
  list_normal_for_conversation(user_id, conversation_id, sequence_cursor, limit)
  next_sequence_no_while_conversation_locked(...)
  create_user(...)
  create_assistant(...)
  create_tool(...)
  find_unmatched_tool_calls(...)
```

事务规则：

- Repository 不自行提交由 Service 编排的多步事务。
- Message sequence 分配前必须持有 Conversation 行锁。
- 为严格执行每用户 Agent Loop 配额，提交新用户消息时锁顺序冻结为 User 行后 Conversation 行，避免跨 Conversation 并发绕过配额，并保持统一锁顺序避免死锁。
- 相同 `client_message_id` 的查找必须能在行锁和唯一约束双重保护下实现幂等。
- 软删除 Conversation 和全部 Message 必须是单事务。
- 启动/完成/失败状态更新应由 Repository 提供明确方法，不允许上层散落任意字段 update。

### 游标契约

- Conversation 列表默认按 `updated_at DESC, id DESC` 稳定排序，游标必须同时包含这两个值。
- Message 列表按 `sequence_no ASC`，游标表示最后已返回的 `sequence_no`。
- Repository 的游标值是内部强类型值；HTTP 游标编码由 Plan 04 负责。

## 明确交付物

1. SQLAlchemy 2.x Async Base、Mixin、Enum 和三类 ORM Model。
2. 异步 Engine/Session factory，与 Plan 01 lifespan 接缝兼容。
3. 单一 Alembic migration head，可从空库创建全部对象。
4. User、Conversation、Message Repository。
5. 幂等开发用户初始化入口。
6. 真实 PostgreSQL 的迁移、约束、Repository、事务和并发测试。
7. Repository 契约说明，供 Plan 04 和 Agent Plan 接入。

## 实施步骤

1. 完整阅读 `SPEC.md`、Plan 01 交接和现有工作树。
2. 启动 Plan 01 的 PostgreSQL Compose，确认使用专用测试数据库或可隔离 schema。
3. 实现 Base、公共 Mixin 和 PostgreSQL 原生 Enum。
4. 实现 User、Conversation、Message Model、关系、索引和可由数据库表达的角色 CHECK Constraint。
5. 配置 Alembic async 环境和 metadata。
6. 生成后人工审查初始 migration，确保：
   - BIGINT Identity 正确；
   - Enum 创建/回滚顺序正确；
   - JSONB、timestamptz、partial unique index 正确；
   - downgrade 不遗漏对象。
7. 实现 Session factory；不得在 import 时连接数据库。
8. 实现默认软删除过滤和 user 隔离 Repository。
9. 实现锁、sequence 分配、幂等查询、状态迁移和事务辅助方法。
10. 实现幂等开发用户初始化。
11. 编写真实 PostgreSQL targeted 测试。
12. 执行迁移往返、Repository、并发和全量 regression。
13. 输出 migration revision、Repository 方法和 Plan 04 接入说明。

## 禁止越界

- 不使用 SQLite、内存数据库或 mock 替代 PostgreSQL 验收。
- 不实现 HTTP Route、Pydantic HTTP Schema 或 OpenAPI。
- 不实现 Agent、Tool、Provider、TaskRegistry、Redis Stream 或 SSE。
- 不创建 Run、Execution、ToolCall 独立表。
- 不创建 message status；Message 只有公共软删除 `status`。
- 不添加 `active_response_message_id` 或其他未在 SPEC 中确认的 Conversation 字段。
- 不物理删除任何业务记录。
- 不暴露 `provider_state` 到日志或测试失败快照。
- 不修改共享依赖、Compose、应用工厂或 SPEC。
- 不访问真实 LLM。

## 自动化验证

### Targeted：真实 PostgreSQL

先启动 PostgreSQL：

```text
docker compose up -d postgres
docker compose ps postgres
```

使用专用测试库执行：

```text
uv run alembic upgrade head
uv run pytest backend/tests/unit/db -q
uv run pytest backend/tests/integration/db -q
```

迁移往返必须在可丢弃的专用测试数据库执行：

```text
uv run alembic downgrade base
uv run alembic upgrade head
uv run alembic current
uv run alembic heads
```

Targeted 测试至少覆盖：

- 三张表均使用 BIGINT Identity；
- 每张表都有 `status/created_at/updated_at`；
- Enum、JSONB、timestamptz 和索引真实存在；
- `updated_at` 在更新和软删除后变化；
- Repository 默认不返回 deleted；
- 任意其他用户 ID 查不到资源；
- Conversation 软删除会同事务软删除 Message；
- `sequence_no` 唯一、稳定、在行锁内递增；
- `client_message_id` partial unique 生效；
- 一个 Tool Call 不能生成两条 Tool Message；
- user/assistant/tool 字段组合约束生效；
- `request_message_id` Service 校验所需查询可用；
- 两个并发事务无法同时把同一 idle Conversation 当作可启动；
- User→Conversation 锁顺序支持跨 Conversation 用户配额串行化；
- 开发用户初始化重复执行无副作用；
- migration downgrade/upgrade 后 schema 等价。

### Full regression

```text
uv run ruff check .
uv run mypy backend/app
uv run pytest -q
```

- 全量测试必须保持 PostgreSQL 可用。
- 不得访问真实 LLM、Anthropic、Gemini 或任何外部模型服务。
- 测试完成后不得删除非测试数据库或用户已有 Docker volume。

## 验收清单

- [ ] 只有一个 Alembic head。
- [ ] 空 PostgreSQL 可 `upgrade head`。
- [ ] migration 往返成功。
- [ ] 三个 Model 使用 BIGINT Identity 和统一公共 Mixin。
- [ ] 所有普通 Repository 查询强制 `user_id` 且排除 deleted。
- [ ] Message 角色约束、唯一约束和索引符合 SPEC。
- [ ] `provider_state` 仅服务端可用。
- [ ] Conversation 行锁和 sequence 分配通过并发测试。
- [ ] User→Conversation 锁顺序和用户配额原语已冻结。
- [ ] 软删除事务和 `updated_at` 行为通过测试。
- [ ] 开发用户初始化幂等。
- [ ] Ruff、mypy、pytest 全量通过。
- [ ] 未修改 API、Agent、SSE、共享依赖或 SPEC。

## 交接说明

交给 Plan 04：

- Model 和 Enum 的完整导入路径；
- Async Session 依赖/Context Manager 用法；
- Repository 实例化方式和全部方法签名；
- Conversation 游标内部结构；
- Message sequence 游标语义；
- User→Conversation 的固定锁顺序；
- `client_message_id` 冲突识别方式；
- 哪些跨行规则必须由 Service 校验；
- migration revision 和测试数据库启动命令。

交给后续 Agent Plan：

- assistant/tool Message 创建方法；
- `request_message_id`、`provider_state` 和 Tool Call 查询契约；
- `mark_idle/mark_failed` 的事务要求；
- 查找未匹配 Tool Call、启动修复所需的 Repository 能力。

最终报告必须列出：

- 新增/修改文件和 migration revision；
- 实际 PostgreSQL 版本；
- 实际执行的 migration、targeted、并发和 full regression 命令；
- 所有结果及测试数量；
- 已冻结的 Repository 签名；
- 未完成项、风险或工作树原有修改。
