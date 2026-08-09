# Phase 1 / Plan 04：认证边界与 Conversation/Message HTTP API

## 状态

- 状态：`completed`
- 实施角色：单一 subagent
- 依据：`docs/specs/phase1/SPEC.md`、已完成的 Plan 01 和 Plan 03
- 完成后更新为：`completed`，并在交接说明中附 OpenAPI 契约、Agent 启动端口和验证结果

## 依赖

- Plan 01 已完成：
  - Settings、应用工厂、Router 接缝、基础错误类型和测试命令已冻结；
  - `backend/app/api/router.py` 的所有权已移交给本 Plan。
- Plan 03 已完成：
  - User/Conversation/Message Model、迁移、Session 和 Repository 已冻结；
  - 真实 PostgreSQL 测试环境可用。
- P02 冻结的 HTTP JSON、分页、错误、幂等响应和 `BaseAgentLoopLauncher` 契约已经通过 Review；本 Plan 不重新定义这些公共协议。
- Redis 可用于 `/health/ready` 的 ping，但本 Plan 不依赖 Redis Stream。
- 不依赖真实 Agent、LangChain、Tool、SSE、前端或真实 LLM。

## 可并行项

- 可与前端页面开发并行，前提是本 Plan 先冻结 OpenAPI 和错误契约。
- 可与 Agent 内部实现并行；双方只通过 P02 冻结的 `BaseAgentLoopLauncher` 对接。
- 不得与其他 subagent 并行修改 `backend/app/api/**`、`backend/app/schemas/**` 或本 Plan 的 Service。
- SSE Plan 可以使用已冻结路径 `/api/v1/conversations/{id}/events` 编写独立代码，但在合并前不得抢占本 Plan Router 文件。

## 独占路径

```text
backend/app/api/dependencies.py
backend/app/api/errors.py
backend/app/api/router.py
backend/app/api/v1/conversations.py
backend/app/api/v1/messages.py
backend/app/api/v1/system.py
backend/app/schemas/common.py
backend/app/schemas/conversation.py
backend/app/schemas/error.py
backend/app/schemas/message.py
backend/app/schemas/system.py
backend/app/services/conversations.py
backend/app/services/message_submission.py
backend/app/services/agent_loop_launcher.py
backend/tests/unit/api/test_conversations*.py
backend/tests/unit/api/test_messages*.py
backend/tests/unit/api/test_system*.py
backend/tests/unit/services/test_conversations*.py
backend/tests/unit/services/test_message_submission*.py
backend/tests/integration/http/**
```

`backend/app/api/v1/events.py`、`backend/app/services/streaming.py` 和对应测试属于 P05；本 Plan 的 Router 可以预留装配接缝，但不得实现或改写 SSE Endpoint。共享包 `__init__.py` 的最终导出和全量 Router 接线由 P11 处理。

本 Plan 不修改：

```text
backend/app/main.py
backend/app/common/config.py
backend/app/db/**
backend/app/agent/**
backend/app/services/streaming.py
backend/app/services/task_registry.py
pyproject.toml
uv.lock
compose.yaml
docs/specs/phase1/SPEC.md
```

如果 Router 无法通过 Plan 01 的稳定接缝装配，停止并报告，不得直接重写应用工厂。

## 目标

交付不依赖真实 Agent 的完整基础 HTTP 边界：

- `/api/v1/bootstrap`、live、ready；
- 开发身份 `CurrentUserProvider` 及未来正式认证替换接口；
- Conversation CRUD 和游标分页；
- Message 历史游标分页；
- 创建 user Message、并发锁、幂等和 Agent Loop 启动边界；
- 统一错误 Envelope、request ID、user 隔离；
- 所有实体 ID 对前端序列化为十进制字符串；
- 通过 Fake `BaseAgentLoopLauncher` 实现独立验证消息提交。

本 Plan 不运行 Agent Loop。实际后台协程接线由后续 Plan 完成。

## 输入与冻结契约

### API 命名空间

- 所有 JSON API 位于 `/api/v1`。
- Swagger UI：`/api/docs`。
- OpenAPI JSON：`/api/openapi.json`。
- 未知 `/api/*` 返回 JSON `404`，不得返回 SPA。
- SSE 路径预留为：

```text
GET /api/v1/conversations/{id}/events
```

本 Plan 不实现该 SSE Endpoint。

### 当前用户与隔离

定义可替换的 `CurrentUserProvider`：

- `DEV_AUTH_ENABLED=true` 时，根据 `DEV_USER_ID` 从 PostgreSQL 获取 Plan 03 初始化的正常用户。
- 用户不存在或已删除时不得隐式创建管理员。
- 非开发环境没有正式 Provider 时必须拒绝启动。
- 用户角色为 `user` 或 `admin`。
- Admin 在 Phase 1 不拥有跨用户读取能力。
- 每次 Repository 调用都显式传递当前 `user_id`。
- 资源不存在、已删除或属于其他用户时统一返回 `404`，不得泄露差异。

### Pydantic Schema 与 ID

- API 不直接返回 ORM 对象。
- 所有 BIGINT 实体 ID 在 JSON 中序列化为十进制字符串。
- URL Path ID 只接受正十进制整数格式。
- `client_message_id` 使用 UUID，不是实体 ID。
- `provider_state` 和内部 `metadata` 不得进入普通 Message API、OpenAPI 示例、日志或错误。
- Schema 至少包括：

```text
BootstrapResponse
HealthLiveResponse
HealthReadyResponse
ConversationCreate
ConversationUpdate
ConversationResponse
ConversationListResponse
MessageCreate
MessageResponse
MessageListResponse
MessageSubmissionResponse
ErrorEnvelope
```

分页 Envelope 冻结为：

```json
{
  "items": [],
  "next_cursor": "opaque-or-null"
}
```

- Conversation 游标是 Plan 03 `(updated_at, id)` 内部游标的不透明、版本化、URL-safe 编码；客户端不能拼装。
- Message 游标是不透明、版本化的 `sequence_no` 编码。
- 无效、篡改或不兼容版本的游标返回统一 `422`。
- page size 的默认值、最大值和 title/content 长度必须使用 Plan 01 已冻结的配置或明确常量；不得从数据库列长度临时猜测。若 Plan 01 未冻结这些值，编码前先在本 Plan 契约测试中显式选定并记录，不得形成前后端不同值。

### System API

```text
GET /api/v1/bootstrap
GET /api/v1/health/live
GET /api/v1/health/ready
```

- bootstrap 返回当前用户和前端 Phase 1 所需的非敏感运行配置。
- bootstrap 不返回 LLM API Key、Base URL 中的凭据、数据库 URL 或 Redis URL。
- live 只确认进程存活，不访问外部依赖。
- ready 检查 PostgreSQL 和 Redis ping；任一失败时返回非 2xx 和统一安全响应。
- ready 不调用 LLM。

### Conversation API

```text
GET    /api/v1/conversations
POST   /api/v1/conversations
GET    /api/v1/conversations/{id}
PATCH  /api/v1/conversations/{id}
DELETE /api/v1/conversations/{id}
GET    /api/v1/conversations/{id}/messages
```

冻结行为：

- Conversation 列表按 `updated_at DESC, id DESC`。
- Message 列表按 `sequence_no ASC`。
- 新建 Conversation 初始标题为“新对话”，`agent_status=idle`。
- PATCH 只允许修改标题；清理首尾空白，拒绝空标题和超长标题。
- DELETE 为软删除。
- 删除 `agent_status=running` 的 Conversation 返回 `409`。
- 删除时 Conversation 及其 Message 在同一事务标记 `deleted` 并刷新 `updated_at`。
- 默认列表、详情、消息和未来 SSE 都将 deleted 视为不存在。

### Message 提交 API

```text
POST /api/v1/conversations/{id}/messages
```

请求：

```json
{
  "content": "你好",
  "client_message_id": "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8"
}
```

成功响应保持 SPEC 结构并返回 `202`：

```json
{
  "conversation": {
    "id": "123",
    "status": "normal",
    "agent_status": "running",
    "events_url": "/api/v1/conversations/123/events"
  },
  "user_message": {
    "id": "456",
    "role": "user",
    "content": "你好",
    "status": "normal"
  }
}
```

规则：

- 一次请求只创建一条 user Message，并最多启动一次 Agent Loop。
- user Message 的 `request_message_id` 为 NULL。
- 按固定顺序锁定 User 行、Conversation 行。
- 在同一事务内完成：
  1. user 和 Conversation 所有权/normal 状态确认；
  2. `client_message_id` 幂等查询；
  3. Conversation busy 检查；
  4. 每用户 active Agent Loop 配额检查；
  5. 分配严格递增 `sequence_no`；
  6. 创建 user Message；
  7. 首条消息时根据已清理文本更新标题；
  8. Conversation 更新为 `running`，清空旧错误，记录开始时间。
- 数据库事务提交成功后才能调用 `BaseAgentLoopLauncher`。
- 不允许 FastAPI `BackgroundTasks` 直接代替未来 TaskRegistry。

### 幂等契约

- 相同 `user_id + conversation_id + client_message_id` 的重复请求返回相同 user Message，不创建新 Message、不分配新 sequence、不再次调用 Launcher。
- 幂等检查优先于 busy 判断，因此原请求运行期间的重试不能误报 `409`。
- 为与 SPEC 当前成功码保持一致，幂等重试也返回 `202`；响应中的 Conversation 状态使用重试时数据库当前状态。
- 若同一 UUID 在其他 Conversation 使用，按各 Conversation 的唯一范围独立处理。
- 唯一约束冲突必须转化为幂等读取，不能返回裸数据库异常。

### BaseAgentLoopLauncher 冻结契约

从 `backend.app.agent` 导入 P02 已冻结的 Base 接口并实现：

```python
class BaseAgentLoopLauncher(ABC):
    @abstractmethod
    def start(
        self,
        request: AgentLoopLaunchRequest,
    ) -> None: ...
```

约束：

- `start()` 只负责把已提交的执行交给未来进程内 TaskRegistry；它不接受 FastAPI Request/Response。
- `AgentLoopLaunchRequest` 中的 ID 均为数据库内部 `int`，不是 HTTP 字符串。
- Launcher 只能在事务提交后调用。
- HTTP 请求结束不得取消未来 Launcher 创建的 Task。
- 本 Plan 的测试只使用记录调用次数和参数的 Fake Launcher。
- 应用默认未接线时使用明确的 Disabled/Unavailable 实现，不得偷偷调用真实 Agent 或把 Fake 用于生产。
- 若 `start()` 同步失败，Service 使用一个新的短事务把仍属于该 `request_message_id` 的 Conversation 标记为 `failed`，写入脱敏稳定错误，然后返回统一 `503`；不得删除已提交的 user Message。
- 后续 Agent Plan 只替换依赖绑定，不修改 HTTP 请求/响应和事务语义。

### HTTP 状态和错误契约

- `202`：Message 已创建或幂等接受，Agent Loop 已交给 Launcher。
- `404`：资源不存在、deleted 或不属于当前用户。
- `409`：Conversation 已有运行中的 Agent Loop；删除 running Conversation 也为 `409`。
- `422`：Pydantic 请求错误、空/超长 content、非法 ID、非法游标。
- `429`：超过用户 active Agent Loop 配额。
- `503`：ready 依赖失败或 Agent Launcher 无法接收执行。

所有普通 HTTP 错误使用：

```json
{
  "error": {
    "code": "conversation_agent_busy",
    "message": "This conversation already has a running agent loop.",
    "request_id": "..."
  }
}
```

- 错误 code 稳定；message 安全可调整。
- 请求校验错误也必须映射为统一 Envelope。
- Provider、数据库、堆栈和 Secret 不进入响应。
- 每个响应应携带或可关联 request ID。

## 明确交付物

1. CurrentUserProvider、开发身份实现和依赖注入。
2. System、Conversation、Message Pydantic Schema。
3. 统一错误 Envelope、异常处理和 request ID。
4. bootstrap、live、ready API。
5. Conversation CRUD 和两类游标分页。
6. Message 提交 Service/API。
7. `BaseAgentLoopLauncher` 的 Disabled 实现和测试 Fake。
8. 使用真实 PostgreSQL的 Service/API 集成测试。
9. OpenAPI 契约快照或等价的 Schema 回归测试。
10. 给 Agent、SSE、前端 Plan 的明确交接。

## 实施步骤

1. 阅读完整 SPEC、Plan 01/03 交接和当前代码。
2. 先编写 Schema、错误 Envelope、分页和 Launcher Base 接口的契约测试。
3. 接管 Plan 01 的 API Router 接缝，不修改应用工厂。
4. 实现 request ID、统一异常映射和 Pydantic 校验错误映射。
5. 实现 CurrentUserProvider 和开发身份依赖。
6. 实现 bootstrap/live/ready；ready 只做 PostgreSQL/Redis ping。
7. 实现 Conversation Service、CRUD 和分页。
8. 实现 Message 历史分页。
9. 实现 MessageSubmissionService：
   - User→Conversation 锁；
   - 幂等优先；
   - busy/配额；
   - sequence、user Message、标题、running 状态事务；
   - commit 后调用 Launcher；
   - Launcher 启动失败修复。
10. 实现 Router，API 层只做协议、DI 和错误映射。
11. 用 Fake Launcher 编写 targeted 单元/集成测试。
12. 使用真实 PostgreSQL验证隔离、软删除、幂等和并发。
13. 生成 OpenAPI 并执行字段泄漏检查。
14. 执行 full regression，输出交接说明。

## 禁止越界

- 不实现真实 AgentLoop、LangChain、LangGraph、模型 Provider、Tool 或 Middleware。
- 不实现 TaskRegistry、`asyncio.create_task()` 或 Worker。
- 不实现 Redis Stream、SSE Endpoint 或 `XADD/XREAD`。
- 不使用 FastAPI BackgroundTasks 运行 Agent。
- 不访问真实 LLM；测试不得依赖互联网。
- 不新增 Run、Execution、ToolCall HTTP/数据库资源。
- 不引入正式登录、OIDC、JWT、Cookie、CSRF 或复杂 RBAC。
- 不允许 Admin 跨用户读取。
- 不返回 ORM 对象、`provider_state` 或内部 `metadata`。
- 不修改数据库 Model、Migration、共享依赖、应用工厂或 SPEC。
- 不实现 SPA fallback 或前端。

## 自动化验证

### Targeted：单元与真实 PostgreSQL 集成

```text
docker compose up -d postgres redis
docker compose ps
uv run alembic upgrade head
uv run pytest backend/tests/unit/api backend/tests/unit/services -q
uv run pytest backend/tests/integration/http -q
```

Targeted 测试至少覆盖：

- 开发用户加载成功；缺失/deleted 用户失败；
- Admin 不可读取其他用户资源；
- 非开发环境缺少正式身份 Provider 时拒绝启动；
- bootstrap 不泄露 Secret；
- live 不访问外部依赖；
- ready 分别处理 PG/Redis 成功和失败；
- Conversation 创建、列表、详情、改名、删除；
- Conversation 游标跨相同时间戳仍稳定；
- Message 按 sequence 游标分页；
- 他人/deleted 资源均为同样的 `404`；
- running Conversation 删除为 `409`；
- 删除 Conversation 与 Message 同事务软删除并刷新时间；
- Message 空值、超长、非法 UUID/ID/游标为统一 `422`；
- 成功提交返回 `202` 和固定响应结构；
- Fake Launcher 在 commit 后收到正确三个 ID；
- 同一 client UUID 重试返回同一 Message 且 Launcher 只调用一次；
- 幂等检查优先于 busy；
- 两个并发请求同一 Conversation 最多一个新执行；
- 用户在不同 Conversation 并发提交不能突破 active 配额；
- busy `409`、配额 `429`；
- Launcher 失败保留 user Message、Conversation 转为 failed、返回安全 `503`；
- 所有错误包含 request ID；
- 普通 API/OpenAPI/日志不包含 `provider_state`、内部 metadata 或 Secret；
- 未知 `/api/*` 返回 JSON `404`。

所有 Agent 启动测试必须使用 Fake `BaseAgentLoopLauncher` 实现，禁止导入或调用真实 LangChain/LLM。

### OpenAPI targeted

生成 OpenAPI JSON 后做稳定快照或结构断言，至少检查：

- 所有路径位于 `/api/*`；
- Message POST 请求/响应与 SPEC 一致；
- 实体 ID 的 JSON Schema 是 string；
- `provider_state` 和内部 metadata 不存在；
- Error Envelope 在 404/409/422/429/503 中可见；
- `/events` 尚未由本 Plan 声明为普通 JSON API。

### Full regression

```text
uv run ruff check .
uv run mypy backend/app
uv run pytest -q
```

- 全量回归使用真实 PostgreSQL完成数据库集成部分。
- Redis 只用于 ready ping；不得创建 Stream。
- 禁止任何真实 LLM 或外部 Provider 网络请求。

## 验收清单

- [x] CurrentUserProvider 可替换，开发身份不伪装成生产认证。
- [x] 所有资源访问显式按 `user_id` 隔离。
- [x] Conversation CRUD 和两类分页契约稳定。
- [x] deleted/越权统一 `404`。
- [x] Message 提交事务、行锁、sequence 和用户配额正确。
- [x] `client_message_id` 幂等且不重复调用 Launcher。
- [x] 仅使用 Fake BaseAgentLoopLauncher 实现验证成功路径。
- [x] Launcher 只在 commit 后调用，失败修复正确。
- [x] 未实现真实 Agent、TaskRegistry、Redis Stream 或 SSE。
- [x] 统一错误 Envelope 和 request ID 覆盖所有已匹配 API 错误路径。
- [x] API/OpenAPI 不泄露私有字段和 Secret。
- [x] P04 targeted、真实 PostgreSQL integration、scoped Ruff 和 mypy 通过；全工作树
  回归交由主 Agent 在更新 P01 的旧 404 断言并合并共享导出后重跑。
- [x] 未修改 DB、共享依赖、应用工厂、前端或 SPEC。

## 交接说明

交给 Agent/TaskRegistry Plan：

- `BaseAgentLoopLauncher.start()` 的精确包级导入路径和签名；
- MessageSubmissionService 保证调用时数据库已提交；
- `request_message_id` 是触发 user Message 的 BIGINT；
- Launcher 同步失败的修复语义；
- 实际实现必须由单进程 TaskRegistry 强持有 Task，不能改 HTTP 契约。

交给 SSE Plan：

- 固定 Endpoint：`/api/v1/conversations/{id}/events`；
- 鉴权仍使用相同 CurrentUserProvider；
- deleted/越权 Conversation 返回 `404`；
- Message POST 响应中的 `events_url`；
- SSE Router 如何加入现有 API Router，不修改 Conversation/Message Schema。

交给前端 Plan：

- OpenAPI JSON 或生成的类型；
- Entity ID 全部为 string；
- Conversation/Message 分页 Envelope 和 opaque cursor；
- Message 提交 `202` 结构；
- 错误 Envelope 和状态码；
- `provider_state` 不属于前端模型。

最终报告必须列出：

- 新增/修改文件；
- OpenAPI 路径和契约差异；
- Fake Launcher 的实现位置及调用断言；
- 实际执行的 targeted、PostgreSQL integration 和 full regression 命令；
- 测试数量与结果；
- 未完成项、风险和工作树原有未触碰修改。

## 实施结果与交接

> 完成日期：2026-07-26  
> 结果：P04 自有实现与验收通过；全工作树最终回归需在并行 P08 完成后由主 Agent 重跑

### 架构与包边界

- 身份替换边界使用显式 `BaseCurrentUserProvider(ABC)`，开发实现
  `DevelopmentCurrentUserProvider` 每次从 PostgreSQL 读取 normal 用户；没有使用
  `typing.Protocol`、隐式鸭子类型或匿名管理员。
- P02 的 `BaseAgentLoopLauncher` 仍是唯一启动抽象。本 Plan 提供 fail-closed 的
  `DisabledAgentLoopLauncher`；所有测试 Launcher 都继承该 Base 并只存在于测试目录。
- Conversation/Message Service 直接使用 P03 从 `backend.app.db` 包级导出的具体 Repository
  和 Pydantic record/command，不增加空壳 Repository Port。
- P04 的 API v1 builder 已从 `backend.app.api.v1` 导出。`backend.app.schemas` 与
  `backend.app.services` 的 P04 包级导出清单已交给主 Agent，与并行 P08 的同文件增量按提交
  顺序统一追加。

### HTTP 与公开 Schema

- 实现路径：
  - `GET /api/v1/bootstrap`
  - `GET /api/v1/health/live`
  - `GET /api/v1/health/ready`
  - `GET|POST /api/v1/conversations`
  - `GET|PATCH|DELETE /api/v1/conversations/{conversation_id}`
  - `GET|POST /api/v1/conversations/{conversation_id}/messages`
- 公开 Conversation/Message BIGINT ID 与 `sequence_no` 均序列化为十进制字符串；Path ID
  额外校验 PostgreSQL BIGINT 上界。
- Conversation 分页使用 `(updated_at, id)`，Message 分页使用 `sequence_no`；两者编码为
  带版本、类型和 SHA-256 完整性校验的 URL-safe opaque cursor。默认 20、最大 100、末页
  `next_cursor=null`。
- cursor decode 独立强制 PostgreSQL BIGINT 上限，Conversation cursor 的 `updated_at`
  必须包含时区。测试证明客户端即使重算合法 SHA-256，也不能绕过这些数据库边界。
- title 先清理首尾空白，再执行 blank 和 500 字符上限校验；带外层空白的 500 字符标题可用，
  清理后 501 字符仍返回 `422`。
- OpenAPI 中 Message POST `202`、Error Envelope、字符串 ID 和公开字段已由结构断言冻结；
  `provider_state`、内部 `metadata`、配置 Secret 和数据库/Redis URL 均不公开。
- 已匹配 API Route 的 Pydantic/AppError/意外异常统一返回 Error Envelope，并携带
  `X-Request-ID`。意外异常映射为脱敏 `internal_server_error`；日志只记录 request ID 和
  异常类型链，不记录原始异常文本。`CancelledError` 不会被 `Exception` 分支吞掉。
- 真实 Route 后追加 `/api/v1/{unmatched_path:path}` catch-all：未知 v1 路径返回统一
  `route_not_found`，已知路径的错误 HTTP method 返回统一 `method_not_allowed`，两者均有
  Error Envelope 与 `X-Request-ID`。更外层未知 `/api/*` 和 SPA fallback 仍由 P12 负责。

### Message 提交与事务语义

- 固定事务顺序为 User 行锁 → Conversation 行锁 → 幂等查询 → busy → 用户运行配额 →
  sequence → user Message → 首条标题 → `mark_running` → commit。
- 相同 `client_message_id` 优先于 busy，重复请求返回当前 Conversation 和原 user Message，
  状态码保持 `202`，不再次调用 Launcher。
- 首条标题对空白折叠后截取 80 字符；公开 title 最大长度与数据库冻结值一致为 500。
- Launcher 只在提交成功后同步调用。失败时保留 user Message，并用新短事务把仍属于原 claim
  的 Conversation 标记为 `failed`。
- 测试 Launcher 从 `start()` 内启动独立 Session 观察任务，并确认此时 user Message 与
  `running` 状态均已对其他事务可见。
- 不同 Conversation 的并发提交使用 `asyncio.Barrier` 同步起跑，真实 PostgreSQL 验证
  User 行锁会串行化配额检查，`max_active_loops_per_user=1` 时只接受一个请求；没有使用固定
  `sleep` 猜测时序。
- 修复竞态不新增数据库字段：首次 `mark_running` 返回的 `agent_started_at` 是本次 claim
  token。修复事务只有在当前状态仍为 `running` 且 `agent_started_at` 与原 claim 完全相等时
  才执行 `mark_failed`。真实 PostgreSQL 负向测试证明旧 Launcher 失败不能误伤后续新 Loop。

### 实际验证

真实基础设施为 Compose PostgreSQL 17 与 Redis 7；HTTP/Service 数据行为使用专用
`pilot_test` PostgreSQL，ready 只对 Redis 执行 `PING`，没有创建 Stream。

```text
uv run pytest backend/tests/unit/api backend/tests/unit/services -q
# 5 passed

uv run pytest backend/tests/integration/http -q
# 20 passed

uv run ruff check <P04 production and test paths>
# All checks passed

uv run mypy backend/app
# Success: no issues found in 66 source files

uv run pytest backend/tests/smoke/test_app.py -q
# 4 passed
```

ready 测试分别把 PostgreSQL 与 Redis 指向本机不可用端口，均得到脱敏 `503
service_not_ready`，响应不包含连接地址或密码。测试未创建 Redis Stream。

补强前的全工作树 `uv run pytest -q` 曾在并行 P08 尚未完成时运行到 105 项后等待
TaskRegistry/Runner 测试并触发 240 秒工具超时；没有出现 P04 失败。P08 结束后 P04 的真实
PostgreSQL HTTP suite 已串行重跑为 20 passed。主 Agent随后已把 P01 的旧默认 404 body
断言升级为冻结 Error Envelope，smoke 4 项全部通过；合并共享导出后仍需重新执行统一三条
后端命令。

### 文件与后续约束

- 生产文件：
  - `backend/app/api/{dependencies.py,errors.py,router.py}`
  - `backend/app/api/v1/{__init__.py,system.py,conversations.py,messages.py}`
  - `backend/app/schemas/{common.py,error.py,conversation.py,message.py,system.py}`
  - `backend/app/services/{agent_loop_launcher.py,conversations.py,message_submission.py}`
- 测试文件：
  - `backend/tests/unit/api/**`
  - `backend/tests/unit/services/**`
  - `backend/tests/integration/http/**`
- 未修改 ORM、Repository、migration、共享依赖、`main.py`、SSE、真实 Agent、前端或 SPEC。
- P11 装配时调用 `configure_http_api()` 注入 Session factory、Redis 和真实 Launcher；不应修改
  本 Plan 的 HTTP 事务与响应语义。
