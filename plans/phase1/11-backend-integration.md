# P11 — 后端纵向集成

> 状态：Completed
> 前置 Plan：P04、P05、P08  
> 可并行：无；这是后端收敛 Plan  
> 主要基础设施：真实 PostgreSQL、真实 Redis、Fake Streaming Model、Fake Tool

## 1. 目标

把已经分别验收的 HTTP、数据库、Redis/SSE 和 LangChain Agent 实现接成一个完整后端闭环：

```text
POST user Message
→ 提交 PostgreSQL 事务
→ TaskRegistry 启动 Agent Runner
→ Fake Model / Fake Tool
→ 完整 Message 写 PostgreSQL
→ Runner 单点调用 BaseAgentEventSink
→ Redis Adapter 写 Redis Stream
→ SSE 断线后按游标续接
```

本 Plan 只负责真实接线和跨层一致性，不新增新的领域能力。

## 2. 输入与冻结契约

开始前必须确认：

- P04 的 HTTP 契约和 `BaseAgentLoopLauncher` 已通过测试。
- P05 的 `BaseAgentEventSink`/Redis Event Store 和 SSE Endpoint 已通过真实 Redis 测试。
- P03/P04 的 Repository/Service 已能适配 P02 `BaseConversationStreamAccess`。
- P08 的 Runner、Middleware、TaskRegistry 和恢复 Port 已通过真实 PostgreSQL测试。
- P02 的 golden fixtures、Completion ID 和内部事件契约没有未处理变更。

如实际实现无法连接，只能增加 Adapter 或依赖注入装配；不得直接改写前置模块的公共行为。确需改约时返回 P02。

## 3. 文件所有权

本 Plan 可以修改：

- `backend/app/main.py`
- `backend/app/api/dependencies.py`
- 后端 Router 的装配文件
- `backend/app/api/v1/messages.py` 和 Events Router 中仅限依赖注入/接线的部分
- 应用 lifespan、启动修复和 shutdown 装配
- `backend/tests/integration/phase1_backend/**`
- 测试应用工厂和测试依赖覆盖

除修复明确的前置 Plan 缺陷外，不修改：

- ORM、Migration 和 Repository 契约。
- Provider/Context、Tool、Middleware 或 Event Store 的业务实现。
- 前端代码、Dockerfile 和生产 SPA 打包。
- 公共 HTTP/SSE 契约和 golden fixtures。

## 4. 交付物

- 生产依赖注入装配：
  - `BaseChatModelAdapter`
  - Tool Registry
  - Agent Factory/Runner
  - TaskRegistry
  - PostgreSQL Repository/Session
  - Redis Event Sink
- `POST /api/v1/conversations/{id}/messages` 在事务提交后启动真实 TaskRegistry。
- `GET /api/v1/conversations/{id}/events` 使用真实 Redis Event Store，并在读 Redis 前完成用户归属校验。
- 应用启动时执行遗留 `running` Conversation 和悬空 Tool Call 修复。
- 应用关闭时取消本进程未完成 Agent Task。
- 使用真实 PostgreSQL/Redis 的后端纵向集成测试。
- 可控的 Scripted Model 和 Fake Tool 测试装配。

## 5. 实施步骤

1. 建立生产和测试两套显式依赖注入装配，不通过全局 monkeypatch 隐式替换模型。
2. 把 P04 的 `BaseAgentLoopLauncher` 连接到 P08 `TaskRegistry.start()`。
3. 把 P08 Runner 的 `BaseAgentEventSink` 连接到 P05 Redis 实现，保持 Runner 为唯一 EventSink 调用者、Redis Adapter 为唯一实际 `XADD` 实现。
4. 装配 Message 提交、Agent 启动和启动失败修复路径。
5. 装配 SSE Endpoint 的 Conversation 鉴权、状态查询和 Event Store。
6. 在 lifespan 中加入启动修复；验证修复完成前 readiness 不成功。
7. 为 Scripted Model 加入显式 barrier，使测试能停在 Tool Call、Tool 完成和最终文本中途。
8. 完成完整后端 happy path、失败和断线续接测试。

## 6. 必须验证的调用顺序

```text
commit user Message + running
→ return 202
→ loop.started
→ tool-call chunks
→ commit assistant(tool_calls)
→ message.persisted
→ tool.started
→ execute Fake Tool once
→ commit tool Message
→ message.persisted
→ tool.completed
→ final text chunks
→ commit final assistant + idle
→ message.persisted
→ loop.completed
→ [DONE]
```

必须额外验证：

- HTTP 请求完成或 SSE 客户端断开不会取消 Agent Task。
- 相同 `client_message_id` 不会第二次启动 Task 或执行 Tool。
- 同一 Conversation 并发提交只有一个进入运行态。
- 一个用户不能订阅另一个用户的 Redis Stream。
- Redis Stream ID 与 JSON Completion ID 不混用。
- Redis/SSE 故障遵循 P02 冻结的降级策略，不破坏 PostgreSQL 事实历史。
- 致命失败保留此前完整 Message，并补齐已持久化但没有结果的 Tool Call。

## 7. 禁止越界

- 不接真实 OpenAI、DeepSeek、Qwen 或其他外部模型。
- 不实现登录、Permission、Hook、Memory、摘要、Todo、Artifact 或 Sandbox。
- 不引入 Worker、任务队列或多个 Uvicorn worker。
- 不借本 Plan 修改前端或生产镜像。
- 不使用固定时长 `sleep` 证明异步顺序。

## 8. 自动化验证

Targeted：

```text
docker compose up -d postgres redis
uv run pytest -m plan11
```

回归：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
```

测试必须使用真实 PostgreSQL 和 Redis，但只能使用 Fake/Scripted Model 和 Fake Tool。所有等待使用 `asyncio.Event`、测试 barrier 或可观测状态，不使用任意固定 sleep。

## 9. 验收清单

- [x] POST Message 到 SSE 完成形成完整后端闭环。
- [x] Tool Call 只执行一次且数据库顺序唯一。
- [x] SSE 中途断开后 Agent 继续运行并可按游标续接。
- [x] 幂等、busy、配额、越权和校验错误保持 P04 契约。
- [x] startup repair 和 shutdown 行为通过测试。
- [x] Runner 是唯一 `BaseAgentEventSink` 调用者，Redis Adapter 是唯一实际 `XADD` 实现。
- [x] API/SSE/日志均不泄漏 `provider_state`。
- [x] P11 targeted、相关 P04/P05 回归、scoped lint、typecheck 与全仓 173 项后端测试通过。

## 10. 交接

完成后向 P12 提供：

- 测试应用启动方式。
- Fake Model barrier 的控制接口。
- 创建开发用户和初始化数据库的命令。
- 完整后端验收命令。
- 可供 Playwright 使用的稳定测试场景及禁止依赖的内部实现。

## 11. 实施结果与交接

> 完成日期：2026-07-26
> 实测基础设施：PostgreSQL 17.10、Redis 7.4（测试 DB 14）
> 结果：P04 → P08 → P05 的真实生产接线完成，6 个 P11 纵向场景通过

### 生产装配

- `create_app(settings, agent_runtime=...)` 现在完成 lazy engine、async Session factory、
  Redis client、Provider Adapter、Tool Registry/Executor、`AgentRunner`、
  `TaskRegistry`、SSE Service 和 HTTP Service 的显式装配；构造应用时不打开数据库、
  Redis 或 Provider 网络连接。
- `AgentRuntimeComponents` 是真实运行时依赖容器。默认实现使用
  `OpenAIChatCompletionsAdapter`、空生产 Tool Registry、`SystemClock`、
  `UUIDCompletionIdFactory` 和唯一 `AgentFactory`；测试显式注入
  `FakeChatModelAdapter` 与测试 Tool，不使用 monkeypatch 或真实 LLM。
- `RepositoryMessagePersistence`、`AgentRunner` 和 `AgentFactory` 直接从各自实现模块装配。
  它们没有从 `backend.app.agent` 根包反向导出，因为该方向会形成
  `db.entities → agent → runner → db` 循环；这是 P08 已记录的唯一包级导出例外。
- P11 新增的安全 API 适配器通过 `backend.app.api` 包级导出：
  `RepositoryConversationStreamAccess`、`TaskScopedRedisAgentEventSink`、
  `UUIDCompletionIdFactory` 与 `get_current_user_id`。

### Redis、SSE 与多 Conversation 隔离

- `TaskScopedRedisAgentEventSink` 实现冻结的 `BaseAgentEventSink`。它以
  `asyncio.current_task()` 为隔离键，要求首个事件为 `harness.loop.started`，从中绑定唯一
  Conversation，先清理该 Conversation 的旧 Stream，再委托唯一
  `RedisAgentEventSink`；Task done callback 删除绑定。后续 Harness Event 若携带其他
  Conversation ID 会 fail closed。
- 同一共享 Runner 可同时服务不同 Conversation，测试以 `asyncio.Barrier` 同时写两个
  Loop，证明各自 Redis Key 只包含本 Conversation 的 `loop.started` 和 `[DONE]`。
- `RepositoryConversationStreamAccess` 使用单条 tenant/status 过滤并按
  `sequence_no DESC LIMIT 1` 读取最近 user Message；deleted/其他用户均在任何 Redis
  读取前返回 `404`。
- Events Router 注入 P04 的 Current User 边界，复用 `AppError` 与
  `ErrorEnvelopeRoute`；它作为 `build_api_router(events_router=...)` 的 child 在 v1
  catch-all 前注册，因此 GET 命中 SSE、错误 method 返回统一 `405
  method_not_allowed`。
- ASGI 级断线测试显式驱动 `receive()` 返回 `http.disconnect`：客户端收到
  `harness.tool.started` 后断开时，TaskRegistry 仍有活动 Task；释放 Tool/final-text
  barrier 后 Tool 只执行一次，并可从断线前 Redis Stream ID 排他续接到唯一 `[DONE]`。

### Lifespan 与终态

- startup 在 yield/readiness 前运行 `LoopRecoveryService.recover_user()`；遗留 running
  Conversation 被修复为 `failed/server_restarted`，悬空 Tool Call 只补一条终止 Tool
  Message。
- shutdown 顺序固定为 `TaskRegistry.shutdown()` → Redis `aclose()` → engine
  `dispose()` → logging shutdown。取消中的 Runner 先把 PostgreSQL 修复为
  `failed/agent_cancelled`，再重新抛出 `CancelledError`。
- Redis 连接失败时 Runner 的单向 degraded 策略仍让完整 assistant Message 和
  Conversation `idle` 正常提交 PostgreSQL；不会写流错误或伪 Message。
- fatal model failure保留此前完整 assistant/tool Message，Conversation 进入 failed，
  公开事件只包含稳定脱敏错误，不产生 `[DONE]`。

### P11 测试应用与 P12 稳定场景

- 测试入口：`backend/tests/integration/phase1_backend/conftest.py` 提供专用真实
  PostgreSQL/Redis 清理；`test_vertical.py` 通过 `AgentRuntimeComponents` 注入
  Scripted Model 和 Fake Tool。
- barrier 控制接口均为测试目录中的 `asyncio.Event`：
  `tool_started/release_tool`、`final_chunk_started/release_final_chunk`；没有固定
  `sleep`。
- Playwright 可依赖的稳定公开场景是：创建 Conversation → POST Message → 默认 SSE
  chunk + Harness lifecycle → `http.disconnect`/重新订阅 → 唯一 `[DONE]` → HTTP
  Message 历史为 `user → assistant(tool_calls) → tool → assistant`。不得依赖 TaskRegistry
  私有字典、LangGraph 内部事件或数据库 metadata。
- 测试数据初始化由 fixture 调用 `UserRepository.ensure_dev_user()`；生产/Playwright
  启动前先执行 `uv run alembic upgrade head`，P12 需在最终启动脚本中提供同一 Repository
  驱动的开发用户初始化命令，不能由应用启动时隐式创建管理员。

### 修改文件

- `backend/app/main.py`
- `backend/app/api/__init__.py`
- `backend/app/api/dependencies.py`
- `backend/app/api/router.py`
- `backend/app/api/v1/events.py`（仅身份、错误和 Router 接线）
- `backend/tests/integration/phase1_backend/conftest.py`
- `backend/tests/integration/phase1_backend/test_vertical.py`
- `plans/phase1/11-backend-integration.md`

`pyproject.toml` 的 `plan11` strict marker 由主 Agent统一注册；P11 未修改 ORM、
Migration、Repository 契约、Provider/Context、Tool/Middleware、P05 Streaming 业务、
前端、Docker 或公共 golden fixtures。

### 实际验证

```text
uv run pytest -m plan11 -q
# 6 passed, 166 deselected

uv run pytest \
  backend/tests/integration/phase1_backend/test_vertical.py::\
  test_http_agent_redis_sse_happy_path_resume_and_isolation -q
# 1 passed in 13.00s（显式 ASGI http.disconnect 场景）

uv run pytest backend/tests/smoke/test_app.py -q
# 4 passed

uv run pytest backend/tests/unit/api backend/tests/unit/services -q
# 5 passed

uv run pytest backend/tests/integration/http -q
# 20 passed

uv run pytest backend/tests/unit/test_streaming.py \
  backend/tests/integration/test_sse_redis.py -q
# 26 passed

uv run ruff check backend/app/main.py backend/app/api \
  backend/tests/integration/phase1_backend
# All checks passed

uv run mypy backend/app
# Success: no issues found in 66 source files
```

主 Agent 在停止所有并行数据库测试后串行执行完整后端回归：
`uv run pytest -q`，结果为 `173 passed in 36.27s`。
