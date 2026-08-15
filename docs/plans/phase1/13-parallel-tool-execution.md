# Phase 1 / Plan 13：并行 Tool 执行维护

> 状态：Completed
> 依赖：P07 Tool 安全执行边界、P08 Agent Runner 与持久化 Middleware
> 修改范围：`backend/app/agent/tools/**`、`backend/app/agent/middleware/tool_execution.py`、`backend/app/agent/runner.py`、`backend/tests/agent/tools/**`、`backend/tests/agent/test_agent_runner_integration.py`、Phase 1 相关文档

## 1. 目标

将同一 assistant Message 的多个 Tool Call 从全链路串行改为：

```text
完整 assistant tool_calls[] 已持久化
  → 校验并冻结批次
  → 各 Tool Handler 并行执行
  → 结果按 tool_calls[] index 有序持久化并发布终态事件
  → 全部 ToolMessage 返回 Agent State
```

性能目标是使一批独立 Tool 的 Handler 阶段耗时从近似求和降为近似最大值，同时不改变 PostgreSQL Message 顺序、HTTP/SSE wire format 和稳定 Tool 错误协议。

## 2. 冻结输入与语义

- 消费 SPEC 0.5 和 `docs/contracts/phase1/decisions.md` 的并行裁决。
- `BaseToolExecutor.execute()` 的参数校验、timeout、脱敏、输出上限和稳定错误保持不变。
- 批次仍要求 index 从零连续、`tool_call_id` 唯一、Invocation 不可变且 Context 一致。
- `tool.started` 在对应 Handler 进入前发出；多个 started 事件可以在第一个 terminal 事件前出现。
- Handler 执行完成顺序不构成持久化顺序。tool Message、`message.persisted` 和 `tool.completed` / `tool.failed` 按 index 提交。
- 可恢复 Tool 失败是正常结果，不取消同批其他调用。未分类异常或取消会 abort 批次并唤醒等待提交者。
- 并行已开始的外部副作用无法回滚；`has_side_effects=True` 的业务 Tool 必须以 `tool_call_id` 幂等，有顺序依赖的 Tool 必须拆成多轮模型调用。

## 3. 交付物

- 用语义明确的 Parallel Batch/Coordinator 取代 Ordered 命名与实现。
- Tool Middleware 将 Handler 执行与持久化/终态事件提交分成两个阶段。
- Tool 单元测试使用 `asyncio.Event` barrier 证明执行重叠、有序提交、可恢复失败和 fatal/cancel 唤醒语义。
- Agent Runner 真实 PostgreSQL 集成测试证明后一 Tool 可在前一 Tool 释放前完成 Handler，但 Message 与 terminal 事件仍按 index 提交。

## 4. 禁止项

- 不修改 Tool argument/output 安全边界、数据库 schema、HTTP/SSE wire format、Provider 参数或 LangChain 版本。
- 不手写 `StateGraph`，不绕过 `create_agent` 的 `awrap_tool_call`。
- 不使用固定 `sleep` 猜测并发，不访问真实 LLM 或外网。
- 不为未来 Phase 新增队列、表、配置或抽象。

## 5. 验证

```bash
uv run pytest backend/tests/agent/tools -q
uv run pytest backend/tests/agent/test_agent_runner_integration.py -q
uv run pytest backend/tests/agent/test_agent_runner_failures.py -q
uv run ruff check backend
uv run mypy backend/app
uv run pytest
```

集成测试使用真实 PostgreSQL；并发证明使用 event/barrier，不用时间猜测。

## 6. 交接

完成日期：2026-08-15。

- `ParallelToolBatch` 已取代 `OrderedToolBatch` 作为生产装配名称；旧名保留为兼容 alias，但具有相同的新并行语义。各 wrapper 通过同一批次立即进入 `BaseToolExecutor`，执行完成后按 index 等待提交令牌。
- Tool Middleware 的 started 事件位于 Handler 前；持久化、persisted 事件和 terminal 事件组成不可穿插的有序提交阶段。
- 可恢复 Tool 失败不 abort 批次；fatal、取消、非法 Invocation 或提交失败会 abort 并唤醒等待者。
- PostgreSQL tool Message 与 completed/failed 事件仍按原 `tool_calls[]` index 稳定；HTTP/SSE wire format、数据库 schema、Tool 安全和错误协议未变。

实际验证：

```text
uv run pytest backend/tests/agent/tools -q
# 19 passed

uv run pytest backend/tests/agent/test_agent_runner_integration.py -q
# 2 passed

uv run pytest backend/tests/agent/test_agent_runner_failures.py -q
# 7 passed

uv run ruff check backend
# All checks passed!

uv run mypy backend/app
# Success: no issues found in 81 source files

env -u ALL_PROXY -u HTTPS_PROXY -u HTTP_PROXY -u all_proxy -u http_proxy -u https_proxy uv run pytest
# 233 passed
```

首次全量 pytest 因本机 SOCKS 代理环境启用但未安装 `socksio`，导致 10 个 Provider 初始化测试失败；仅对测试进程清除代理变量后，最终全部 233 项通过。
