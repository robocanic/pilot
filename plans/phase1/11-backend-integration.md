# P11 — 后端纵向集成

> 状态：Pending  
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

- [ ] POST Message 到 SSE 完成形成完整后端闭环。
- [ ] Tool Call 只执行一次且数据库顺序唯一。
- [ ] SSE 中途断开后 Agent 继续运行并可按游标续接。
- [ ] 幂等、busy、配额、越权和校验错误保持 P04 契约。
- [ ] startup repair 和 shutdown 行为通过测试。
- [ ] Runner 是唯一 `BaseAgentEventSink` 调用者，Redis Adapter 是唯一实际 `XADD` 实现。
- [ ] API/SSE/日志均不泄漏 `provider_state`。
- [ ] Targeted tests、全量回归、lint 和 typecheck 全部通过。

## 10. 交接

完成后向 P12 提供：

- 测试应用启动方式。
- Fake Model barrier 的控制接口。
- 创建开发用户和初始化数据库的命令。
- 完整后端验收命令。
- 可供 Playwright 使用的稳定测试场景及禁止依赖的内部实现。
