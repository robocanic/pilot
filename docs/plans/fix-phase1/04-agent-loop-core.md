# fix-phase1 / Plan 04: Agent Loop Core Fixes (Runner, Middleware & Persistence) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire `Turn` lifecycle, TTFT (`first_token_at`), cumulative `usage`, and active-path windowed `load_context` into `AgentRunner` and `RepositoryMessagePersistence`; fix F2 terminal commit ordering and middleware `after_model` order; implement F3 `invalid_tool_calls` Option A self-healing; add redacted structured logging (F4); harden `chunk_position == "last"` and `_repair_cancelled` timeout (F6); and inject `BaseAgentEventSinkFactory` (F7).

**Architecture:** Decouple assistant message persistence (`persist_assistant`) from final Turn/Conversation completion (`complete_turn`). Inside the graph, `after_model` executes `LimitMiddleware` before `MessagePersistenceMiddleware` (fixing the LangChain reverse-order trap), and `MessagePersistenceMiddleware` never flips PostgreSQL to `IDLE`. After `graph.astream()` exits cleanly, `AgentRunner` writes `agent.loop.completed` + `[DONE]` to Redis first, triggers the optional `on_before_complete` hook (so `TaskRegistry` frees the active slot while keeping a strong draining reference), and then commits `complete_turn` atomically in PostgreSQL.

**Tech Stack:** Python 3.12, LangChain `create_agent`, LangGraph `astream(version="v2")`, SQLAlchemy async, Pydantic v2, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0, §2.3, §3 F2–F7)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P02（PostgreSQL `turns` 与 Repositories）与 P03（Provider `stream_usage` 与 Tool 加固）均完成并交接。
- **并行性**：Wave 3；可与 P06（前端）并行；P05 等待本 Plan 完成。
- **独占路径**：
  - `backend/app/agent/runner.py`
  - `backend/app/agent/context.py`
  - `backend/app/agent/middleware/**`
  - `backend/tests/agent/test_context.py`
  - `backend/tests/agent/test_agent_runner_integration.py`
  - `backend/tests/agent/test_agent_runner_failures.py`
- **禁止项**：禁止添加 Loop 级墙钟总超时；禁止吞掉 `asyncio.CancelledError`；禁止用固定 `sleep` 证明异步时序；禁止修改 `backend/app/db/**`、`services/**`、`api/**`、`main.py` 或 `frontend/**`。

## Global Constraints

- `create_agent` executes `after_model` hooks in **reverse order** of `middleware=(...)`; `LimitMiddleware` MUST run its `aafter_model` **before** `MessagePersistenceMiddleware.aafter_model` (`SPEC.md` §3 F2).
- Terminal completion order: `agent.loop.completed` + `[DONE]` written to EventSink → `on_before_complete` callback (slot release) → `persistence.complete_turn(...)` commits `Turn=completed` + `Conversation=idle` (`SPEC.md` §3 F2).
- `invalid_tool_calls` Option A: entries with non-empty `id` and `name` are persisted in `assistant.tool_calls` (raw string args preserved) and executed through the Tool batch to yield `ToolErrorCode.INVALID_ARGUMENTS` `ToolMessage` + `agent.tool.failed`; entries missing `id` or `name` fail with `agent_invalid_tool_call` (`SPEC.md` §3 F3).
- `first_token_at` is recorded in memory on the first non-empty assistant delta without extra DB I/O during streaming, and persisted alongside assistant/terminal DB writes (`SPEC.md` §2.2).
- `_repair_cancelled` uses a bounded timeout (default `5.0` seconds) and always re-raises `asyncio.CancelledError` (`SPEC.md` §3 F6, `AGENTS.md` §3).
- No loop-level wall-clock timeout (`SPEC.md` §3 F6).

## Review Focus

- `AIMessage` containing `tool_calls` that exceed `max_tool_calls`: `LimitMiddleware.aafter_model` must fire BEFORE `MessagePersistenceMiddleware.aafter_model`, so the over-limit assistant message is NOT persisted to PostgreSQL and no synthetic tool repair is needed.
- `AIMessage` containing a mix of 1 valid tool call and 1 `invalid_tool_calls` entry (with valid `id` + `name` and truncated JSON `args`): both must be persisted in original order, the valid tool runs normally, the invalid one persists `tool_invalid_arguments` + emits `agent.tool.failed`, and the model receives both `ToolMessage`s on the next turn.
- `AIMessage` with partial transition text (`"Let me check..."`) + 1 `invalid_tool_calls` entry missing `id`: must fail with `agent_invalid_tool_call`, NOT silently persist `"Let me check..."` as a completed final answer.
- A model emitting a `chunk_position == "last"` chunk that ALSO carries `"final text"` or `finish_reason="stop"`: must emit that delta before closing `completion_window`.
- A model emitting a trailing usage-only `AIMessageChunk` (`content=""`, `tool_call_chunks=[]`, `usage_metadata={...}`): must NOT emit an empty SSE chunk or error, and its `usage_metadata` must be accumulated into `TurnUsage`.

---

### Task 1: Refactor `RepositoryMessagePersistence` for `Turn`, Active Window & Decoupled `complete_turn`

**Files:**
- Modify: `backend/app/agent/middleware/message_persistence.py:121-476`
- Modify: `backend/app/agent/context.py:18-129`
- Test: `backend/tests/agent/test_context.py`
- Test: `backend/tests/agent/test_agent_runner_integration.py`

**Interfaces:**
- Consumes: `TurnRepository`, `MessageRepository.list_active_context_window`, `MessageRepository.find_unmatched_tool_calls(..., turn_id=...)` (from P02); `BaseMessagePersistence` (from P01)
- Produces:
  - `RepositoryMessagePersistence(session_factory: AsyncSessionFactory, adapter: BaseChatModelAdapter, *, context_message_limit: int)` implementing updated `BaseMessagePersistence` (`load_context`, `persist_assistant`, `persist_tool_result`, `complete_turn`, `fail_and_repair`)
  - Helper `extract_step_usage(message: AIMessage) -> TurnUsage | None`

- [ ] **Step 1: Write the failing persistence & active-window tests**

Add tests in `backend/tests/agent/test_agent_runner_integration.py` and `test_context.py`:
```python
async def test_repository_persistence_decouples_final_message_from_complete_turn(pg_session_factory: AsyncSessionFactory) -> None:
    persisted, usage = await persistence.persist_assistant(
        ctx, final_ai_msg, "chatcmpl_1", first_token_at=t1, step_usage=TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    )
    assert persisted.turn_id == ctx.turn_id
    assert usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    # Conversation & Turn must STILL be running until complete_turn is called
    assert (await _load_conversation(ctx)).agent_status is AgentStatus.RUNNING
    assert (await _load_turn(ctx)).turn_status is TurnStatus.RUNNING

    final_usage = await persistence.complete_turn(ctx, final_message_id=persisted.id, first_token_at=t1)
    assert final_usage == usage
    assert (await _load_conversation(ctx)).agent_status is AgentStatus.IDLE
    assert (await _load_turn(ctx)).turn_status is TurnStatus.COMPLETED
    assert (await _load_turn(ctx)).final_message_id == persisted.id
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/agent/test_agent_runner_integration.py::test_repository_persistence_decouples_final_message_from_complete_turn -v`
Expected: FAIL (`AttributeError: complete_turn`).

- [ ] **Step 3: Implement `RepositoryMessagePersistence` updates in `backend/app/agent/middleware/message_persistence.py`**

- `load_context(context)`: fetch `request = await messages.get_request_user_message(...)`, then call `messages.list_active_context_window(user_id, conversation_id, max_sequence_no=request.sequence_no, message_limit=self._context_message_limit)`.
- `persist_assistant`: pass `turn_id=context.turn_id`, call `turns.record_model_step(..., first_token_at=first_token_at, step_usage=step_usage)`, return `(_to_persisted(record), updated_turn.usage)`. Do NOT call `conversations.mark_idle`.
- `persist_tool_result`: pass `turn_id=context.turn_id`, call `turns.increment_tool_calls(...)`.
- `complete_turn`: lock `User -> Conversation`, call `turns.mark_completed(..., final_message_id=final_message_id, first_token_at=first_token_at)` and `conversations.mark_idle(...)`, return `updated_turn.usage`.
- `fail_and_repair`: query `find_unmatched_tool_calls(..., turn_id=context.turn_id)`, insert repair `ToolMessage` rows with `turn_id=context.turn_id`, call `turns.mark_failed(...)` and `conversations.mark_failed(...)`, return `updated_turn.usage`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest backend/tests/agent/test_context.py backend/tests/agent/test_agent_runner_integration.py::test_repository_persistence_decouples_final_message_from_complete_turn -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/agent/middleware/message_persistence.py backend/app/agent/context.py backend/tests/agent/test_context.py backend/tests/agent/test_agent_runner_integration.py
git commit -m "feat(agent): wire Turn lifecycle, usage, and active context window into persistence"
```

---

### Task 2: Fix `after_model` Order & Implement F3 `invalid_tool_calls` Option A Self-Healing

**Files:**
- Modify: `backend/app/agent/middleware/message_persistence.py:329-458`
- Modify: `backend/app/agent/middleware/tool_execution.py:32-195`
- Modify: `backend/app/agent/middleware/limits.py:54-72`
- Test: `backend/tests/agent/test_agent_runner_failures.py`
- Test: `backend/tests/agent/test_agent_runner_integration.py`

**Interfaces:**
- Consumes: `AIMessage.tool_calls`, `AIMessage.invalid_tool_calls`, `ToolErrorCode.INVALID_ARGUMENTS`
- Produces:
  - Normalized call extraction supporting both valid `tool_calls` and Option-A recoverable `invalid_tool_calls` (with non-empty `id` and `name`) in `MessagePersistenceMiddleware` & `ToolExecutionMiddleware`
  - `MessagePersistenceMiddleware.final_message_id: int | None` and `cumulative_usage: TurnUsage | None`
  - `AgentPersistenceError("agent_invalid_tool_call", ...)` when any `invalid_tool_calls` entry lacks `id` or `name`

- [ ] **Step 1: Write the failing tests for F3 Option A & `LimitMiddleware` ordering**

Add tests in `backend/tests/agent/test_agent_runner_failures.py` and `test_agent_runner_integration.py`:
```python
async def test_invalid_tool_call_with_id_and_name_heals_via_invalid_arguments_tool_message() -> None:
    # Step 1: scripted model returns 1 valid tool call + 1 invalid_tool_calls(id="bad_1", name="echo", args="{broken")
    # Step 2: scripted model receives both ToolMessages (valid ok + bad_1 tool_invalid_arguments) and replies "Fixed"
    # Assert: Turn completes, assistant message persisted both calls, bad_1 emitted agent.tool.failed(tool_invalid_arguments),
    # and final reply is "Fixed".

async def test_invalid_tool_call_missing_id_fails_instead_of_completing_with_partial_text() -> None:
    # Scripted model returns content="Let me check..." + invalid_tool_calls=[{"id": None, "name": "echo", "args": "{bad"}]
    # Assert: Turn fails with error_code == "agent_invalid_tool_call", Conversation is FAILED (NOT IDLE).

async def test_limit_middleware_blocks_over_limit_tool_calls_before_persistence() -> None:
    # max_tool_calls=1, model returns 2 tool calls
    # Assert: Turn fails with "agent_tool_call_limit", 0 assistant messages persisted (LimitMiddleware ran BEFORE persistence).
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/agent/test_agent_runner_failures.py backend/tests/agent/test_agent_runner_integration.py -k "invalid_tool_call or blocks_over_limit" -v`
Expected: FAIL

- [ ] **Step 3: Implement F3 Option A & Middleware count alignment**

1. Update `LimitMiddleware.aafter_model` to count `len(message.tool_calls) + len(message.invalid_tool_calls)`.
2. In `MessagePersistenceMiddleware.aafter_model`:
   - Inspect `message.invalid_tool_calls`: if any item has missing/blank `id` or `name`, raise `AgentPersistenceError("agent_invalid_tool_call", "The model returned a malformed Tool Call.")`.
   - Combine valid `tool_calls` and recoverable `invalid_tool_calls` into ordered `PersistedToolCall`s (preserving raw `args` string for invalid calls instead of failing `_JSON_OBJECT.validate_python`).
   - Persist assistant message via `persist_assistant(..., first_token_at=..., step_usage=extract_step_usage(message))` (never calling `complete_turn` here).
   - If the combined batch is non-empty: register the full batch in `self._tool_execution.register_batch(...)`; for any recoverable `invalid_tool_calls`, inject `ToolMessage(content=invalid_arguments_json, ...)` or allow LangGraph's `ToolNode` / `ToolExecutionMiddleware` to process them in index order!
     - **Important LangGraph spike note**: LangChain's `ToolNode` passes `invalid_tool_calls` directly as `ToolMessage(status="error")` without calling `awrap_tool_call` in some versions — verify exact `ToolNode` behavior on `invalid_tool_calls` during this step! If `ToolNode` bypasses `awrap_tool_call` for `invalid_tool_calls`, handle them deterministically right in `MessagePersistenceMiddleware.aafter_model` by either: (a) persisting + emitting `tool.started` → `message.persisted` → `tool.failed(tool_invalid_arguments)` and returning `{"messages": [ToolMessage(...)]}` via LangGraph state update when all calls are invalid (plus jumping back to `model`), or (b) normalizing invalid calls into `AIMessage.tool_calls` with a sentinel wrapper handled in `ToolExecutionMiddleware.awrap_tool_call` so mixed valid+invalid batches keep exact `index` ordering through `ParallelToolBatch`!
     - Prefer approach (b) when mixed valid+invalid calls occur, or verify with a 1-line `uv run python` check against the installed LangChain version so mixed-batch index ordering is 100% deterministic.
   - If the combined batch is empty: set `self.final_message_id = persisted.id` and emit `InternalMessagePersisted(message=persisted, completion_id=completion_id, usage=cumulative_usage)`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest backend/tests/agent/test_agent_runner_failures.py backend/tests/agent/test_agent_runner_integration.py -k "invalid_tool_call or blocks_over_limit" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/agent/middleware backend/tests/agent/test_agent_runner_failures.py backend/tests/agent/test_agent_runner_integration.py
git commit -m "feat(agent): enforce after_model limit order and self-heal invalid_tool_calls"
```

---

### Task 3: Refactor `AgentRunner` (Sink Factory, F2 Terminal Sequence, F4 Logs, F6 Tail Chunk & Shutdown Timeout)

**Files:**
- Modify: `backend/app/agent/runner.py:1-599`
- Test: `backend/tests/agent/test_agent_runner_integration.py`
- Test: `backend/tests/agent/test_agent_runner_failures.py`

**Interfaces:**
- Consumes: `BaseAgentEventSinkFactory`, `BaseMessagePersistence.complete_turn`, `TurnUsage`
- Produces:
  - `AgentRunner.__init__(..., event_sink_factory: BaseAgentEventSinkFactory, cancel_repair_timeout_seconds: float = 5.0, ...)`
  - `async def run(self, context: AgentExecutionContext, *, on_before_complete: Callable[[], None] | None = None) -> None`
  - Middleware tuple ordered as `middleware=(persistence, limits, tool_execution)` (with explicit comment explaining `create_agent` runs `awrap_model_call` outer-to-inner and `aafter_model` inner-to-outer, so `limits.aafter_model` runs BEFORE `persistence.aafter_model`!)

- [ ] **Step 1: Write the failing Runner tests (F2 barrier, F4 caplog, F6 tail chunk & cancel timeout)**

Add tests in `backend/tests/agent/test_agent_runner_integration.py` and `test_agent_runner_failures.py`:
```python
async def test_runner_writes_completed_and_done_before_releasing_and_completing_turn() -> None:
    events: list[str] = []
    # Spy sink appends "loop.completed" / "[DONE]" to events;
    # on_before_complete appends "release_slot";
    # persistence.complete_turn appends "complete_turn".
    await runner.run(context, on_before_complete=lambda: events.append("release_slot"))
    assert events[-4:] == ["agent.loop.completed", "[DONE]", "release_slot", "complete_turn"]

async def test_runner_emits_delta_on_chunk_position_last_and_ignores_usage_only_chunk() -> None:
    # Scripted stream emits AIMessageChunk(content="tail", chunk_position="last", response_metadata={"finish_reason": "stop"})
    # Assert SSE received chunk with content="tail" and finish_reason="stop", and completion_window closed cleanly.

async def test_runner_logs_redacted_fatal_error_and_sink_degradation(caplog: pytest.LogCaptureFixture) -> None:
    # Force sink.append failure then force provider RuntimeError("api_key=sk-1234567890")
    # Assert warning logged once for sink degradation, error logged for fatal error, "sk-1234567890" absent from caplog.text.

async def test_runner_repair_cancelled_times_out_and_reraises_cancelled_error() -> None:
    # Use hanging persistence.fail_and_repair + cancel_repair_timeout_seconds=0.05
    # Cancel task -> verify CancelledError is re-raised promptly and timeout error logged.
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/agent -k "before_releasing or chunk_position_last or logs_redacted or repair_cancelled_times_out" -v`
Expected: FAIL

- [ ] **Step 3: Implement `AgentRunner` updates in `backend/app/agent/runner.py`**

1. Inject `event_sink_factory: BaseAgentEventSinkFactory` and `cancel_repair_timeout_seconds: float = 5.0`; obtain `outbound = _OutboundWriter(self._event_sink_factory.for_context(context), context=context)` per `run()`.
2. Pass `middleware=(persistence, limits, tool_execution)` (verify `awrap_model_call` still runs `limits` since only `limits` implements `awrap_model_call`, and `aafter_model` runs `limits` first, then `persistence`!).
3. Capture `first_token_at` on the first non-empty assistant chunk delta (`chunk is not None` with text or tool delta) using `self._clock.now()`.
4. On `message.chunk_position == "last"`: call `_to_openai_chunk(...)` FIRST and emit if non-None, THEN `completion_tracker.finish(message.id)` and `completion_window = None`.
5. Include `turn_id=str(context.turn_id)` on every `AgentEventEnvelope`, and `usage` on `MessagePersistedData` (assistant), `LoopCompletedData`, and `LoopFailedData`.
6. After `graph.astream()` exits cleanly:
   - Append `LOOP_COMPLETED(final_message_id=..., usage=persistence.cumulative_usage)` and `[DONE]` to `outbound`;
   - Invoke `if on_before_complete is not None: on_before_complete()`;
   - Call `await self._persistence.complete_turn(context, final_message_id=persistence.final_message_id, first_token_at=first_token_at)`.
7. Add `_LOGGER = logging.getLogger(__name__)` logging in `_OutboundWriter.append` (first degradation `warning`) and `AgentRunner.run` `except Exception` (`error` with `conversation_id`, `turn_id`, `request_message_id`, `error_code`, `exception_type`).
8. Wrap `_repair_cancelled` DB call with `asyncio.timeout(self._cancel_repair_timeout_seconds)`, log `error` on `TimeoutError`/`Exception`, and always re-raise `asyncio.CancelledError`.

- [ ] **Step 4: Run full agent test suite, Ruff & mypy**

Run:
```bash
uv run pytest backend/tests/agent -q
uv run ruff check backend/app/agent backend/tests/agent
uv run mypy backend/app/agent
```
Expected: All PASS, 0 lint/type errors.

- [ ] **Step 5: Commit & Record Handoff**

```bash
git add backend/app/agent/runner.py backend/tests/agent
git commit -m "feat(agent): align terminal commit sequence, add logs, and harden streaming"
```

## 验收与交接

- 待 P04 完成后回填：实际验证命令结果、`AgentRunner.__init__` 与 `run(..., on_before_complete=...)` 最终签名，供 P05 装配使用。
