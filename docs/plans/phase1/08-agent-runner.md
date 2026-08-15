# Phase 1 / Plan 08：LangChain Agent Middleware 与 Runner 集成

> 状态：Completed（P08 scoped；全仓 pytest 由主 Agent 在并行 Plan 稳定后串行复验）  
> 维护说明：本 Plan 记录的“Tool 全生命周期串行”历史语义已被 P13 取代；当前契约为 Tool Handler 并行、结果按 index 有序提交。
> 依赖：
> - Plan 02 共享契约、裁决项和 LangChain Spike
> - PostgreSQL ORM/Repository/Migration Plan 已完成
> - Plan 06 Provider Adapter、Context Builder 和 Fake Model
> - Plan 07 Tool Registry、Executor、Ordered Coordinator 和 Fake Tool
> 可并行项：可与 HTTP API、Redis/SSE Transport 和前端 UI 并行；本 Plan 自己实现 TaskRegistry，并使用 Fake EventSink，不等待 Redis 实现  
> 独占路径：
> - `backend/app/agent/factory.py`
> - `backend/app/agent/middleware/**`
> - `backend/app/agent/runner.py`
> - `backend/app/services/task_registry.py`
> - `backend/app/services/loop_recovery.py`
> - `backend/tests/agent/test_agent_runner_integration.py`
> - `backend/tests/agent/test_agent_runner_failures.py`
> - `backend/tests/services/test_task_registry.py`
> - `backend/tests/services/test_loop_recovery.py`

## 1. 目标

使用真实 `langchain.agents.create_agent`、真实 PostgreSQL Repository 和应用 Middleware 跑通完整 Agent Loop，但用 Fake Model、Fake Tool 和 Fake EventSink 隔离外部系统。

本 Plan 要证明最关键的一致性闭环：

```text
模型流式输出
→ 完整 assistant Message 提交 PostgreSQL
→ Tool 严格顺序执行
→ Tool Message 提交 PostgreSQL
→ 下一次模型调用
→ 最终 assistant 与 Conversation idle 原子提交
```

同时固定 Runner 是唯一 EventSink 写入者、未完成 delta 不落 PostgreSQL、可恢复 Tool 失败能够继续，以及致命错误会保留已完成历史并补齐悬空 Tool Call。本 Plan 还实现进程内 `TaskRegistry` 和使用真实 PostgreSQL 的启动修复。

本 Plan 不接 HTTP，不连接 Redis，不使用真实 LLM。

## 2. 输入与冻结契约

### 2.1 输入

- Plan 02：
  - 全部共享数据模型/Base 接口。
  - `BaseAgentLoopLauncher` 和 `AgentLoopLaunchRequest`。
  - 已确认的 Completion ID、EventSink 故障、`[DONE]` 和流 API 契约。
  - `create_agent` Middleware/stream 实测轨迹。
- PostgreSQL Plan：
  - Conversation/Message ORM。
  - Message Repository 和事务 API。
  - Conversation 行锁、`sequence_no` 分配、final+idle 原子提交、fail-and-repair。
- Plan 06：
  - Context Builder。
  - 生产/Fake `BaseChatModelAdapter` 实现。
  - Scripted Streaming `BaseChatModel`。
- Plan 07：
  - Registry、Executor、Ordered Coordinator。
  - Fake Tools。

### 2.2 Factory 契约

`AgentFactory` 只负责组合：

```text
BaseChatModel
+ LangChain BaseTools
+ system_prompt
+ application middleware
→ create_agent(...)
```

约束：

- 不包含 HTTP、Redis、数据库会话创建或 Task 创建逻辑。
- Phase 1 不传 Checkpointer/Store，不手写 `StateGraph`。
- Middleware 顺序显式、稳定并由集成测试固定。

### 2.3 Middleware 契约

至少实现：

1. **Message Persistence Middleware**
   - 使用完整 `AIMessage` 作为持久化事实，不使用 Runner 自己聚合的 delta 代替。
   - 有 Tool Calls：先提交完整 assistant，再允许任何 Tool 执行。
   - 无 Tool Calls：在同一事务中提交最终 assistant 并把 Conversation 置为 `idle`。
   - 提交成功后才通过 Runtime Stream Writer 发出内部 `message.persisted`。

2. **Tool Execution Middleware**
   - 在完整 assistant Tool Calls 已注册后进入 Ordered Coordinator。
   - Tool 真正开始前发内部 `tool.started`。
   - 成功或可恢复失败均先提交唯一 Tool Message。
   - 提交成功后依次发内部 `message.persisted`、`tool.completed` 或 `tool.failed`。
   - 只有完成持久化后才把 `ToolMessage` 返回 Agent State。

3. **Limit Middleware**
   - 限制模型调用次数和 Tool Call 总数。
   - 对外只产生应用稳定错误码，不依赖 LangChain 异常文本。

Middleware 不得调用 EventSink/Redis；只能写 Runtime custom stream。

### 2.4 Runner 契约

Runner：

- 从真实 PostgreSQL 加载上下文。
- 创建模型、Tool snapshot 和 Agent。
- 消费 Plan 02 已验证的 `messages/updates/custom` 流。
- 把 Provider-neutral chunk/internal event/终态交给唯一 EventSink。
- 使用可注入 Clock 与 Completion ID Factory，保证测试确定性。
- 维护 Loop 开始、成功、致命失败和终态修复。
- 不把 LangChain/LangGraph 内部状态或技术执行 ID暴露为业务实体。

Runner 不持久化流式占位 assistant。完整 Message 的落库时机由 Middleware 保证。

### 2.5 EventSink 测试契约

本 Plan 使用 `FakeEventSink`：

- 只在内存中追加 `OutboundStreamEvent`。
- 返回确定性的伪 Stream ID。
- 可配置在第 N 次 append 失败。
- 记录精确顺序，不做 Redis/SSE 文本序列化。

EventSink 失败行为必须严格遵循 Plan 02 已裁决策略；不得在本 Plan 另选语义。

### 2.6 TaskRegistry 与恢复契约

`TaskRegistry` 实现 Plan 02 的 `BaseAgentLoopLauncher`，并以 `conversation_id` 为唯一 Key：

- 使用 `asyncio.create_task()` 启动 Runner。
- 同一 Conversation 已有活动 Task 时返回稳定 busy 错误，不能覆盖旧 Task。
- Registry 持有 Task 强引用，并在 done callback 中清理。
- HTTP 请求协程的完成/取消不传播到后台 Task；该行为通过 Launcher 边界保证，而不是依赖 FastAPI 对象。
- shutdown 可以取消并等待本进程内未完成 Task。
- Task 未捕获异常必须进入 Runner fatal boundary，不能只留在 callback 日志中。

`LoopRecoveryService` 使用真实 PostgreSQL：

- 应用启动时把遗留 `agent_status=running` 的 Conversation 修复为 `failed/server_restarted`。
- 对已持久化但缺少匹配 Tool Message 的 Tool Call，只补写缺失的脱敏终止 Tool Message。
- 修复只处理数据库历史，不尝试从 Redis 或 LangGraph state 恢复执行。
- 重复运行恢复服务必须幂等。

## 3. 明确交付物

- `agent/factory.py`
  - 基于 `create_agent` 的唯一构建入口。
- `agent/middleware/message_persistence.py`
- `agent/middleware/tool_execution.py`
- `agent/middleware/limits.py`
- `agent/middleware/__init__.py`
- `agent/runner.py`
  - Agent Loop 编排、流消费、唯一 EventSink 写入、终态与错误修复。
- `services/task_registry.py`
  - `BaseAgentLoopLauncher` 的进程内实现、强引用、去重、done cleanup 与 shutdown。
- `services/loop_recovery.py`
  - 遗留 running Conversation 和悬空 Tool Call 的启动修复。
- 使用真实 PostgreSQL 的集成测试：
  - 成功多轮 Tool Loop。
  - 多 Tool 严格顺序。
  - 可恢复 Tool 失败。
  - 模型/Tool/Middleware/限制致命失败。
  - EventSink 故障。
  - provider_state 保存恢复。
- TaskRegistry 和 Loop Recovery 的自动化测试。
- Fake EventSink 仅放在本 Plan 的测试模块或现有共享测试路径中，不新增 Redis 依赖。

## 4. 实施步骤

1. 确认 PostgreSQL 测试环境：
   - 必须是 PostgreSQL，不得用 SQLite 代替。
   - 执行真实 Alembic migration 或项目统一测试数据库初始化。
   - 每个测试隔离数据，不能依赖执行顺序。
2. 实现 Factory，严格使用 Plan 02 验证过的 `create_agent` 参数和 Middleware 顺序。
3. 实现 Message Persistence Middleware：
   - 从完整 `AIMessage` 提取标准内容、Tool Calls 和 Provider State。
   - 使用真实 Repository 分配 `sequence_no`。
   - 中间 assistant 提交后再发内部事件。
   - 最终 assistant 与 `idle` 原子提交。
4. 实现 Tool Execution Middleware：
   - 使用 Plan 07 Ordered Coordinator 和 Executor。
   - 对每个 Tool Call 形成且只形成一个 Tool Message。
   - 可恢复错误形成脱敏 Tool Message 后继续 Agent。
5. 实现 Limit Middleware，并对内置 Middleware 做 Adapter，避免异常文本进入稳定错误码。
6. 实现 Runner：
   - 写 loop started。
   - 加载 Context、构造 model/tools/agent。
   - 消费实际多模式异步流。
   - 只把标准化的 Provider-neutral 输出交给 Fake EventSink。
   - 成功后输出 message persisted、loop completed 和按契约决定的 `[DONE]`。
7. 实现 fatal boundary：
   - 不保存当前未完成 assistant delta。
   - 保留此前已提交 assistant/tool Message。
   - 查询已持久化但缺失结果的 Tool Calls。
   - 按原数组顺序补写唯一、脱敏的终止 Tool Message。
   - 把 Conversation 更新为 `failed` 并发出 loop failed。
8. 添加所有成功/失败集成场景，断言 PostgreSQL 和 Fake EventSink 的双重轨迹。
9. 实现 `TaskRegistry`：
   - 实现冻结的 `BaseAgentLoopLauncher`。
   - 按 Conversation 去重并持有强引用。
   - done callback 获取异常并完成清理。
   - shutdown 显式取消和等待。
10. 实现 `LoopRecoveryService`，用真实 PostgreSQL 验证 `server_restarted` 修复、Tool Result 补齐和重复执行幂等。

## 5. 禁止越界

- 不实现 FastAPI Endpoint、HTTP Schema、认证依赖或 SPA。
- 不连接 Redis，不实现 Redis Stream、SSE frame、EventSource、游标或 heartbeat。
- 不使用真实 OpenAI、DeepSeek、Qwen 或其他模型。
- 不创建 Worker 或队列；TaskRegistry 仅管理当前 Python 进程内的 asyncio Task。
- 不添加 Checkpointer、Store、Permission Mode、Hook、Memory 或上下文摘要。
- 不注册待办、产物、OpenSandbox 或其他业务 Tool。
- 不手写 `StateGraph`。
- 不引入 Run、Execution 或 ToolCall 数据库表/API。
- 不修改 PostgreSQL 模型/Repository、Plan 02 契约、Plan 06/07 实现；发现缺口时先报告给主 Agent。
- 不修改 `docs/specs/phase1/SPEC.md`、全局依赖或独占路径之外的文件。

## 6. 自动化验证

### 6.1 Targeted

测试前启动项目约定的 PostgreSQL 测试服务，然后执行：

```bash
uv run pytest backend/tests/agent/test_agent_runner_integration.py -q
uv run pytest backend/tests/agent/test_agent_runner_failures.py -q
uv run pytest backend/tests/services/test_task_registry.py -q
uv run pytest backend/tests/services/test_loop_recovery.py -q
```

必须使用：

- 真实 PostgreSQL。
- Fake Streaming Model/Adapter。
- Fake Tool。
- Fake EventSink。

不得使用：

- SQLite。
- Redis。
- HTTP TestClient。
- 真实 LLM 或任何外部网络。

至少验证以下精确成功轨迹：

```text
loop.started
model chunk(s) with fragmented tool_calls
assistant committed
message.persisted
tool.started
tool executed
tool message committed
message.persisted
tool.completed
second model call
final text chunk(s)
final assistant + conversation idle committed atomically
message.persisted
loop.completed
[DONE] according to the frozen contract
```

至少验证以下失败轨迹：

- Tool 参数错误 → 错误 Tool Message → tool.failed → 模型继续。
- Tool timeout/超大输出按冻结分类处理。
- 第二次模型调用失败时，之前 assistant/tool 保留，当前 delta 不落库。
- 已持久化 Tool Call 尚无 Tool Message 时，fatal repair 只补缺失结果。
- 模型调用或 Tool Call 达到限制时 Conversation 进入 `failed`。
- EventSink 第 N 次失败时遵循 Plan 02 的 degraded/fatal 裁决，PostgreSQL 不产生伪 Message。
- Provider 私有状态可以供下一次模型调用恢复，但 Fake EventSink 中完全不可见。
- 同一 Conversation 不能在 TaskRegistry 中启动两个 Task。
- Launcher 调用方结束不会取消后台 Task；done callback 会观察异常并移除强引用。
- shutdown 会取消并等待所有未完成 Task。
- startup recovery 把遗留 `running` 修复为 `failed/server_restarted`，只补缺失 Tool Message，重复运行不产生重复数据。

### 6.2 Full regression

```bash
uv run pytest backend/tests -q
uv run ruff check backend
uv run mypy backend/app
```

全量测试仍必须保持无真实 LLM 网络访问。若项目有统一 PostgreSQL 测试脚本，优先使用该脚本并报告实际命令。

## 7. 验收清单

- [x] 使用真实 `create_agent`，没有手写 `StateGraph`。
- [x] 集成测试使用真实 PostgreSQL，而不是 SQLite。
- [x] 模型、Tool 和 EventSink 全部为 Fake，未访问真实 LLM/Redis/HTTP。
- [x] 完整 assistant 总是在任何 Tool 副作用前提交。
- [x] 每个 Tool Message 总是在返回 Agent State/下一次模型调用前提交。
- [x] 多 Tool 严格按数组 index 执行并各自产生唯一 Tool Message。
- [x] 最终 assistant 与 Conversation `idle` 原子提交。
- [x] 未完成 delta 从不写入 PostgreSQL。
- [x] 可恢复 Tool 错误后 Agent 可以继续。
- [x] fatal repair 保留已完成历史并只补齐缺失 Tool Result。
- [x] Runner 是唯一 EventSink 调用者。
- [x] Middleware/Tool/Provider 不接触 EventSink。
- [x] Provider State 不进入 Fake EventSink 或公开事件模型。
- [x] Completion ID、EventSink 故障和 `[DONE]` 行为符合 Plan 02 冻结契约。
- [x] TaskRegistry 实现 `BaseAgentLoopLauncher`，按 Conversation 去重并正确管理 Task 生命周期。
- [x] Loop Recovery 使用真实 PostgreSQL 通过 startup repair 与幂等测试。
- [ ] targeted、Ruff、mypy 已通过；全仓 pytest 因并行窗口和命令超时未取得最终完成结果，由主 Agent 串行复验。

## 8. 交接说明

交接给 HTTP 和 Redis/SSE Plan 时必须提供：

- `AgentRunner.run(...)` 的稳定调用签名及所需依赖。
- EventSink 接收到的全部 `OutboundStreamEvent` 类型和顺序。
- Fake EventSink 的测试轨迹。
- 成功、可恢复失败、致命失败三种 PostgreSQL 最终状态。
- Runner 如何接受可注入 Clock、Completion ID Factory 和 Execution Context。
- `BaseAgentLoopLauncher`/TaskRegistry 的稳定调用方式、busy 错误和 shutdown 方法。
- `LoopRecoveryService` 的 lifespan 调用时机和幂等保证。
- 哪些异常已映射为稳定应用错误码。
- targeted/full regression 的实际命令和结果。

Redis/SSE 实现只需替换 EventSink Base 接口，不得重新解释 Agent 生命周期；HTTP 只负责原子创建 user Message、将 Conversation 置为 `running` 并调用本 Plan 的 `BaseAgentLoopLauncher`，不得复制 Agent Loop。

## 9. 实施结果与交接

> 完成日期：2026-07-26  
> 实测数据库：PostgreSQL 17.10（P03 专用 `pilot_test`）
> 结果：P08 独占实现和 13 个 targeted 场景通过；没有 P02/P03/P06/P07 契约变更

### 稳定生产入口

- `backend.app.agent.factory.AgentFactory.build(...)`
  - 输入 `BaseChatModel`、不可变 Tool snapshot、system prompt 和显式 Middleware 序列。
  - 唯一调用 `langchain.agents.create_agent`；不传 Checkpointer/Store，没有手写
    `StateGraph`。
- `backend.app.agent.runner.AgentRunner.run(context: AgentExecutionContext) -> None`
  - 构造顺序固定为 `LimitMiddleware → MessagePersistenceMiddleware →
    ToolExecutionMiddleware`。
  - Runner 依赖注入 `BaseChatModelAdapter`、`ProviderConfig`、
    `BaseMessagePersistence`、`BaseToolRegistry`、`BaseToolExecutor`、
    `BaseAgentEventSink`、`BaseCompletionIdFactory`、`BaseClock`、`AgentFactory` 和限额。
  - P11 从 `backend.app.agent.runner` 与 `backend.app.agent.factory` 直接装配；这些实现不从
    `backend.app.agent` 根包反向导出，避免 `db.entities → agent → runner → db` 循环。
- `RepositoryMessagePersistence`
  - 每次 I/O 使用独立 `AsyncSession`；锁顺序为 User → Conversation。
  - `persist_assistant()`、`persist_tool_result()`、`persist_final_and_complete()` 和
    `fail_and_repair()` 实现冻结 `BaseMessagePersistence`。
  - 完整 `AIMessage` 是 assistant 落库事实；final assistant 与 Conversation `idle`
    同事务提交；fatal repair 只补 unmatched Tool Call。
- `TaskRegistry`
  - `start(AgentLoopLaunchRequest) -> None`，同 Conversation 重复启动抛
    `AgentLoopBusyError(code="conversation_agent_busy")`。
  - `async shutdown() -> None` 取消并等待全部强引用 Task；done callback 调用
    `task.exception()` 观察边界外异常并移除引用。
- `LoopRecoveryService.recover_user(user_id: int) -> int`
  - 在 lifespan 启动时对 Phase 1 开发用户调用。
  - 遗留 `running` 修复为 `failed/server_restarted`，只补缺失 Tool Message；第二次调用
    返回 `0` 且不产生重复数据。

### 顺序、一致性与事件轨迹

成功 Tool Loop 的冻结轨迹为：

```text
agent.loop.started
chat.completion.chunk(s)
assistant committed
agent.message.persisted
agent.tool.started
tool executed
tool message committed
agent.message.persisted
agent.tool.completed / agent.tool.failed
next model call
final assistant + Conversation idle committed atomically
agent.message.persisted
agent.loop.completed
[DONE]
```

- Completion ID 由 Runner 在每个 model-node 窗口创建。Runner 同时记录该窗口所有已验证的
  chunk ID 和 LangChain `chunk_position=last` ID，使 P06 Fake 与锁定 LangChain sentinel
  都能关联完整 `AIMessage`；公开 ID 不采用 Provider ID 或 Message ID。
- `chunk_position=last` 是锁定版本追加的空 sentinel，只用于关闭 Completion 窗口；回归测试
  明确断言最终文本 chunk 不重复、不丢失。
- Tool 的 ordered turn 覆盖完整
  `started → execute → persist tool → message.persisted → completed/failed`，不是只包住
  Tool handler。集成测试在第一个 Tool 的持久化处设置 barrier，证明第二个 Tool 在前一个
  terminal event 后才开始；数据库 Tool Message 顺序固定为原 `tool_calls[]` index。
- EventSink 第一次异常后本轮单向 degraded，后续不再 append；Agent 与 PostgreSQL 继续到
  正常终态，Conversation 不写流错误。成功路径只有一个、位于 `loop.completed` 后的
  `OutboundDone`；失败路径无 `[DONE]`。
- Middleware、Provider 和 Tool 不持有 EventSink；只有 Runner 把类型化 custom event
  转换为公开 Agent Event。`provider_state` 只持久化/回传模型，公开事件负向断言不可见。

### 失败语义

- `AgentLimitError`：
  - `agent_model_call_limit`
  - `agent_tool_call_limit`
- Persistence/stream 完整性错误使用 `agent_*` 稳定码，例如
  `agent_completion_unmatched`、`agent_invalid_tool_arguments`。
- Tool batch fatal 使用 P07 的 `tool_batch_invalid`、`tool_call_duplicate`、
  `tool_batch_aborted`。
- 未分类模型/Middleware/Tool 基础设施异常统一为
  `agent_execution_failed / The Agent Loop could not complete.`，不暴露原异常。
- 可恢复 Tool 错误仍使用 P07 冻结的 `tool_*` code，先持久化唯一错误 Tool Message，再发
  `agent.tool.failed`，模型继续。
- `CancelledError` 进入 repair boundary 后继续抛出；测试在首个 `loop.started` sink append
  barrier 取消，证明 Conversation 修复为 `failed` 且取消没有被吞掉。

### 修改文件

- `backend/app/agent/factory.py`
- `backend/app/agent/middleware/__init__.py`
- `backend/app/agent/middleware/limits.py`
- `backend/app/agent/middleware/message_persistence.py`
- `backend/app/agent/middleware/tool_execution.py`
- `backend/app/agent/runner.py`
- `backend/app/services/task_registry.py`
- `backend/app/services/loop_recovery.py`
- `backend/tests/agent/test_agent_runner_integration.py`
- `backend/tests/agent/test_agent_runner_failures.py`
- `backend/tests/services/test_task_registry.py`
- `backend/tests/services/test_loop_recovery.py`
- `docs/plans/phase1/08-agent-runner.md`

主 Agent 在共享 `backend.app.services.__init__` 中统一导出
`TaskRegistry`、两个 Launcher 错误、`LoopRecoveryService` 和 `LoopRecoveryError`；P08
没有修改共享装配、P02 契约、P03 Repository、P06 Provider/Context、P07 Tool 或依赖。

### 实际验证

```text
uv run pytest backend/tests/agent/test_agent_runner_integration.py -q
# 2 passed

uv run pytest backend/tests/agent/test_agent_runner_failures.py -q
# 7 passed

uv run pytest backend/tests/services/test_task_registry.py -q
# 3 passed

uv run pytest backend/tests/services/test_loop_recovery.py -q
# 1 passed

uv run ruff check backend
# All checks passed（共享 schemas 导入顺序修复后复验）

uv run mypy backend/app
# Success: no issues found in 66 source files
```

全仓 `uv run pytest backend/tests -q` 第一次在工具 120 秒上限时运行至 47% 且当时无失败；
第二次为响应 ordered-lifecycle 关键 review 主动终止，不能记为通过。主 Agent将在并行 P04
停止改动后串行复验全仓 pytest；P08 targeted 已在 lifecycle 修复后全部重跑通过。测试仅使用
真实 PostgreSQL、P06 Scripted Model、P07 Fake Tool 和内存 EventSink，没有访问真实
LLM、Redis、HTTP 或外网。
