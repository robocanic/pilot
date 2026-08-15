# Phase 1 / Plan 07：Tool Registry、校验与严格顺序执行

> 状态：Completed  
> 维护说明：本 Plan 记录的“全链路严格串行”历史语义已被 P13 取代；当前契约为 Tool Handler 并行、结果按 index 有序提交。
> 依赖：Plan 02 已冻结 Tool 数据模型/Base 接口，并实测锁定版本中 `create_agent` 的多 Tool 调度方式
> 可并行项：可与 Provider/Context、PostgreSQL、Redis/SSE 和前端 Plan 并行；Plan 08 在本 Plan 完成后接入 Tool Middleware  
> 独占路径：
> - `backend/app/agent/tools/**`
> - `backend/app/schemas/tool.py`
> - `backend/tests/agent/tools/**`
> - `backend/tests/fakes/tools.py`

## 1. 目标

实现无业务语义的通用 Tool 基础设施：

- 只有显式注册的 Tool 能暴露给模型。
- Tool 参数由 Pydantic 校验。
- 服务端 Execution Context 与模型 arguments 严格分离。
- Tool 执行具有超时、输出大小、脱敏和稳定错误码。
- 一个 assistant Message 中的多个 Tool Call 即使被 LangChain 并发调度，也按 `tool_calls` 数组 index 严格执行。
- 为 Plan 08 提供 LangChain `BaseTool` 列表、Provider-neutral Executor 和可控 Fake Tool。

本 Plan 不负责 PostgreSQL 持久化、Agent Middleware、Redis 事件或 HTTP API。

## 2. 输入与冻结契约

### 2.1 输入

- Plan 02 的：
  - `AgentExecutionContext`
  - `ToolInvocation`
  - `ToolExecutionResult`
  - `BaseToolRegistry`
  - `BaseToolExecutor`
- 配置：
  - `TOOL_TIMEOUT_SECONDS`
  - `TOOL_MAX_OUTPUT_BYTES`
  - `AGENT_MAX_TOOL_CALLS_PER_LOOP` 由后续 Limit Middleware 使用
- Plan 02 对多 Tool 调度和 Ordered Coordinator 的实测结论。

### 2.2 Tool 定义契约

每个 Tool 至少声明：

- 稳定唯一的 `name`。
- 面向模型的 `description`。
- Pydantic `args_schema`。
- 异步执行函数。
- Tool Result 序列化函数或明确的 JSON/string 输出规则。
- 默认 timeout 和最大输出大小。
- `has_side_effects` 元数据。

约束：

- Tool 名称只在显式 Registry 中查找，不允许动态 import、`eval`、命令或代码执行。
- 模型 arguments 只能包含 Tool 的业务参数。
- `user_id`、`conversation_id` 和 `request_message_id` 只从 `AgentExecutionContext` 注入。
- 模型即使提交同名归属字段，也必须被 Schema 拒绝或忽略，绝不能覆盖服务端 Context。
- Tool Result 在进入模型前必须完成序列化、大小检查和敏感信息过滤。
- Phase 1 的生产 Registry 可以为空；Fake Tool 只在测试 Registry 中注册。

### 2.3 严格顺序契约

Ordered Coordinator 以一次完整 assistant Message 的 Tool Call 数组为批次，至少记录：

- `tool_call_id`
- 数组 `index`
- 当前允许执行的 index
- 每个调用的完成/失败状态

即使 LangChain 为多个 Tool wrapper 创建并发 coroutine，也必须保证：

```text
tool_calls[0] started
tool_calls[0] finished or recoverably failed
tool_calls[1] started
tool_calls[1] finished or recoverably failed
...
```

不得仅保证“开始顺序”，也不得让后一个 Tool 的副作用在前一个 Tool 完成前发生。

Coordinator 只协调执行，不写 PostgreSQL、不发布 Redis/SSE，也不创建新的 Run/ToolCall 业务实体。

## 3. 明确交付物

- `tools/base.py`
  - Tool 定义、稳定错误类型和结果序列化边界。
- `tools/registry.py`
  - 显式注册、重复名检测、snapshot 和 LangChain `BaseTool` 转换。
- `tools/executor.py`
  - 参数校验、async 执行、timeout、输出上限、脱敏和错误映射。
- `tools/ordered.py`
  - 每个 Agent Loop/assistant Tool Call batch 隔离的 Ordered Coordinator。
- `backend/tests/fakes/tools.py`
  - 无业务副作用的成功 Tool。
  - 慢/快顺序 Tool。
  - 可恢复失败 Tool。
  - 超时、超大输出和敏感输出 Tool。
- 完整 targeted 测试。

## 4. 实施步骤

1. 从 `backend.app.agent` 导入 Plan 02 的共享数据模型/Base 接口，不复制定义。
2. 实现 Tool Definition 和 Registry：
   - 注册时检查名称、描述和 Pydantic Schema。
   - 重复名称立即失败。
   - snapshot 返回不可被调用方修改的稳定视图。
3. 实现 LangChain `BaseTool` 转换：
   - JSON Schema 来自 Pydantic。
   - wrapper 只能调用应用 Executor。
   - wrapper 不接触 PostgreSQL、Redis 或 FastAPI。
4. 实现 Tool Executor：
   - 聚合完成的 arguments JSON 才允许进入。
   - Pydantic `model_validate` 为最终参数校验。
   - 使用异步 timeout。
   - 规范化返回值，执行大小检查和敏感信息过滤。
   - 将未知 Tool、非法参数、timeout、过大输出和内部异常映射为稳定结果/异常。
5. 根据 Plan 02 的实测结果实现 Ordered Coordinator：
   - 在 assistant 完整 `tool_calls` 已知后注册批次。
   - 并发 wrapper 按 index 等待令牌。
   - 可恢复失败也必须释放下一个 index。
   - fatal/cancel 必须唤醒并终止所有等待者，防止泄漏 Task。
6. 实现测试 Fake Tools，并记录开始、结束、参数、Context 和副作用顺序。
7. 添加并发、取消、错误和安全负向测试。

## 5. 禁止越界

- 不实现 Message Persistence Middleware 或 Agent Runner。
- 不连接 PostgreSQL、Redis 或真实外部服务。
- 不发布 `agent.*` 事件；生命周期事件由 Plan 08 Middleware 产生。
- 不实现 HTTP API、Permission Mode、用户审批或 Hook 插件系统。
- 不注册待办、产物、OpenSandbox、文件、命令或代码执行 Tool。
- 不添加 S3/OpenSandbox SDK。
- 不依赖 Provider SDK。
- 不手写 `StateGraph`。
- 不修改 Plan 02 共享契约、`docs/specs/phase1/SPEC.md`、全局依赖或独占路径之外的文件。

## 6. 自动化验证

### 6.1 Targeted

```bash
uv run pytest backend/tests/agent/tools -q
```

必须覆盖：

- 显式注册、未知 Tool 和重复名称。
- Pydantic 合法/非法 arguments。
- 模型参数不能覆盖服务端 user/conversation/request Message ID。
- timeout。
- 输出大小上限。
- 敏感结果脱敏。
- 内部异常不会把堆栈或 Secret 返回模型。
- 两个或更多 wrapper 并发进入时，副作用严格按数组 index 开始并完成。
- 第一个 Tool 可恢复失败后第二个 Tool 才开始。
- fatal/cancel 时等待 coroutine 不泄漏。
- 相同 `tool_call_id` 在单批次中的重复注册被拒绝。

所有测试使用 Fake Tool，不得访问真实 LLM、网络、文件系统外部资源或命令执行环境。

### 6.2 Full regression

```bash
uv run pytest backend/tests -q
uv run ruff check backend
uv run mypy backend/app
```

如果基础工程提供统一命令，使用统一命令并单独报告 Tool targeted suite。

## 7. 验收清单

- [x] 生产 Tool 只能来自显式 Registry。
- [x] Tool Schema 由 Pydantic 生成并作为最终参数校验。
- [x] 服务端 Context 无法被模型 arguments 覆盖。
- [x] timeout、输出上限、脱敏和稳定错误码均有测试。
- [x] 多 Tool 即使并发调度也严格按 `tool_calls[]` index 完整执行。
- [x] 可恢复失败能释放下一个 Tool；fatal/cancel 不泄漏等待任务。
- [x] Tool 基础设施不接触 PostgreSQL、Redis、HTTP 或 Provider SDK。
- [x] Fake Tool 可直接供 Plan 08 使用。
- [x] targeted、P07 scoped Ruff 和 scoped mypy 通过；全仓回归交由主 Agent 在并行
  P03/P06 稳定后统一复跑。
- [x] 测试未访问真实 LLM 或外网。

## 8. 交接说明

交接给 Plan 08 时必须提供：

- Registry 创建、注册和 snapshot 示例。
- 如何把 `AgentExecutionContext` 注入 LangChain Tool wrapper。
- Ordered Coordinator 如何注册一批完整 Tool Calls、如何标记完成/失败。
- Executor 的稳定错误码列表及可恢复/fatal 分类。
- Fake Tool 的导入路径和调用轨迹断言方式。
- targeted/full regression 的实际结果。

如果锁定版本的 `create_agent` 无法让 Ordered Coordinator 获得可靠的完整 Tool Call 顺序，不得退回并行执行，也不得手写 `StateGraph`；应停止并回到 Plan 02 报告契约缺口。

## 9. 实施结果与交接

> 完成日期：2026-07-26  
> 结果：P07 独占实现与 targeted 验收通过；无契约、配置或依赖变更

### 生产接口

- `ToolDefinition` 是冻结 Pydantic Model，包含稳定名称、描述、`args_schema`、异步
  handler、可选 timeout/输出上限和 `has_side_effects`。`args_schema` 必须设置
  `extra="forbid"`，且不得声明 `user_id`、`conversation_id` 或
  `request_message_id`。
- `ToolRegistry(default_timeout_seconds=..., default_max_output_bytes=...)` 只暴露显式
  `register()` 的 Tool。`snapshot(context)` 返回 insertion-ordered tuple，每个
  LangChain `StructuredTool` 通过 `InjectedToolCallId` 获取真实调用 ID，并通过闭包注入
  服务端 `AgentExecutionContext`。
- `ToolRegistry.executor` 返回与 Registry 配对的 `BaseToolExecutor`。`execute(invocation)`
  只按显式名称解析 Tool，依次完成 JSON object 校验、保留字段拒绝、Pydantic
  `model_validate`、异步 timeout、输出序列化、UTF-8 byte 上限与敏感值脱敏。
- `OrderedToolCoordinator.register_batch(invocations)` 在完整 assistant Tool Calls 已知后
  返回隔离的 `OrderedToolBatch`。Plan 08 对并发 wrapper 调用
  `await batch.execute(invocation, registry.executor)`；只有当前 index 完整成功或返回可恢复
  失败后才释放下一 index。
- Batch 要求 index 从零连续、`tool_call_id` 唯一且所有调用共享同一个
  `AgentExecutionContext`。等待中或执行中取消、Executor fatal 会 abort 并唤醒等待者；
  单独的重复进入只拒绝重复 coroutine，不中止已在执行的合法调用。

所有生产符号从 `backend.app.agent.tools` 的 `__init__.py` 导出。没有新增 `Protocol`、
隐式鸭子接口或仅转发的 Port。

### 错误分类

Executor 返回的下列错误是可恢复的 `ToolExecutionResult`，模型可继续：

| code | 含义 |
| --- | --- |
| `tool_not_found` | Tool 未显式注册 |
| `tool_invalid_arguments` | JSON、Schema 或保留 Context 字段非法 |
| `tool_timeout` | 超过 Tool/default timeout |
| `tool_output_too_large` | 序列化后的 UTF-8 输出超过上限 |
| `tool_execution_failed` | Tool 内部异常或返回值不符合 `ToolOutput` |

所有错误内容均为稳定、脱敏 JSON，不包含原异常或堆栈。`tool_batch_invalid`、
`tool_call_duplicate` 和 `tool_batch_aborted` 是 Agent 内部的 fatal/编排错误；取消继续向上
传播 `CancelledError`。

### Plan 08 接入约束

- LangChain Tool wrapper 能注入真实 `tool_call_id`，但 LangChain 不向 BaseTool handler
  注入 assistant 数组 index；wrapper 内部的直接 Executor 调用不依赖 index。
- Plan 08 必须从完整 `AIMessage.tool_calls` 注册真实的 `ToolInvocation.index`，并在
  `wrap_tool_call` 中用该 Invocation 进入 `OrderedToolBatch`。不得从 wrapper 内部的默认
  index 推断顺序。
- Fake Tool 从 `backend.tests.fakes.tools` 导入；`ToolTrace.entries` 和显式
  `asyncio.Event` barrier 用于断言副作用顺序，不访问网络、文件、命令或真实 LLM。

### 修改文件

- `backend/app/agent/tools/__init__.py`
- `backend/app/agent/tools/base.py`
- `backend/app/agent/tools/registry.py`
- `backend/app/agent/tools/executor.py`
- `backend/app/agent/tools/ordered.py`
- `backend/tests/fakes/tools.py`
- `backend/tests/agent/tools/test_registry.py`
- `backend/tests/agent/tools/test_executor.py`
- `backend/tests/agent/tools/test_ordered.py`
- `docs/plans/phase1/07-tools.md`

没有修改 P02 冻结契约、`docs/specs/phase1/SPEC.md`、共享 `schemas/__init__.py`、配置、依赖文件或其他
Plan 的实现。

### 实际验证

```text
uv run pytest backend/tests/agent/tools -q
# 20 passed

uv run ruff check backend/app/agent/tools backend/tests/agent/tools backend/tests/fakes/tools.py
# All checks passed

uv run mypy backend/app/agent/tools
# Success: no issues found in 5 source files
```

全仓验证在并行实施窗口中实际尝试过，但当时被其他尚未完成的独占路径阻塞：

```text
uv run pytest backend/tests -q
# collection error: P03 的 backend.app.db 尚未导出 MessageRole

uv run ruff check backend
# P03 backend/tests/unit/db/test_models.py import block 尚未排序

uv run mypy backend/app
# P03 repository 与 P06 provider 的并行暂态类型错误
```

这些失败均不位于 P07 修改路径。主 Agent 将在 P03/P06 稳定后、P07 单独提交前统一复跑
全仓 pytest、Ruff 和 mypy。

主 Agent 验收时另补充了两项边界收紧：

- 对结构化 `ToolOutput` 递归检查 `api_key`、`authorization`、`password`、`secret`、
  `token` 等敏感键，而不只依赖序列化字符串正则。
- Ordered Batch 除 call ID/index 外还校验执行时的完整 `ToolInvocation` 与注册快照相同，
  防止 arguments、name 或服务端 Context 在等待期间被替换。

后续只读审查又补充：

- 结构化敏感键匹配覆盖 `access_token`、`client_secret` 等复合后缀。
- mutated/non-member Invocation 属于 fatal `tool_batch_invalid`，会 abort/notify 已等待
  coroutine；无害的重复进入仍只拒绝重复调用，不中止合法调用。

补强后 targeted 从 17 项增至 20 项，P07 scoped Ruff 与 strict mypy 继续通过。
