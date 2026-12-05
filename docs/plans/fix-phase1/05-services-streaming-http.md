# fix-phase1 / Plan 05: Services, Redis `turn_id` Streaming, HTTP API & App Assembly Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire `Turn` creation into `MessageSubmissionService`, expose `GET /api/v1/conversations/{conversation_id}/turns`, isolate Redis Streams by `turn_id` with cold-start waiting (F1), align `TaskRegistry` slot release with `on_before_complete` and bounded `shutdown` (F2/F6), switch `LoopRecoveryService` to query `turns` directly (F5), replace `TaskScopedRedisAgentEventSink` with `RedisAgentEventSinkFactory` (F7), and assemble everything in `main.py`.

**Architecture:** Keep `MessageSubmissionService` atomic under `User -> Conversation` row locks (`user` message + `Turn(running, parent_turn_id, attempt_no=1, is_active=TRUE)` + `Conversation(running)` in one transaction). Key Redis Streams strictly by `conversation:{cid}:turn:{turn_id}:events` with zero cross-turn `clear()`. Hold strong references to draining tasks in `TaskRegistry._draining_tasks` after `on_before_complete` frees `_active_tasks[cid]` so the next turn never collides with a finishing task while shutdown still tracks every coroutine.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy async, Redis Streams (`redis.asyncio`), Pydantic v2, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0, §2.3, §3 F1, F2, F5–F7)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P04（Agent Loop 核心修复）完成并交接。
- **并行性**：Wave 4；可与 P06 并行；P07 等待 P05 与 P06 均完成。
- **独占路径**：
  - `backend/app/services/__init__.py`、`conversations.py`、`loop_recovery.py`、`message_submission.py`、`streaming.py`、`task_registry.py`
  - `backend/app/api/__init__.py`、`dependencies.py`、`v1/conversations.py`、`v1/events.py`、`v1/messages.py`
  - `backend/app/main.py`
  - `backend/tests/services/**`、`backend/tests/unit/test_streaming.py`、`backend/tests/unit/services/**`、`backend/tests/integration/http/**`、`backend/tests/integration/test_sse_redis.py`、`backend/tests/integration/phase1_backend/**`、`backend/tests/smoke/**`、`backend/tests/support/streaming/**`
- **禁止项**：禁止使用固定 `sleep` 验证异步竞态（必须用 `asyncio.Event`/barrier）；禁止用 mock 替代真实 PostgreSQL/Redis 跑集成测试；禁止保留依赖 `asyncio.current_task()` 的 `TaskScopedRedisAgentEventSink`；禁止修改 `frontend/**`。

## Global Constraints

- Redis Stream key is strictly `conversation:{conversation_id}:turn:{turn_id}:events` (`SPEC.md` §3 F1).
- No cross-turn Redis `clear()`; stale turn streams expire via TTL (`SPEC.md` §3 F1).
- Cold-start SSE rule: when `state.agent_status is AgentStatus.RUNNING` and `cursor == ZERO_STREAM_ID` and `first_id is None`, enter `XREAD BLOCK` loop instead of immediately emitting `STREAM_RESET(stream_missing)` (`SPEC.md` §3 F1).
- Non-zero cursor (`cursor != ZERO_STREAM_ID`) with missing stream MUST still emit `STREAM_RESET(stream_missing)`.
- `TaskRegistry.shutdown(timeout_seconds: float = 10.0)` must never block process exit indefinitely (`SPEC.md` §3 F6).
- `GET /api/v1/conversations/{conversation_id}/turns` enforces tenant isolation (`404 conversation_not_found` for non-owned or deleted conversations).

## Review Focus

- Idempotent `POST /messages` replay (same `client_message_id`) returning the existing `user_message` AND its existing `Turn` (`turn_id` identical, `parent_turn_id` unchanged, no second Turn created, no second Task launched).
- SSE connecting on Turn 2 while Turn 1's Redis Stream still exists in Redis: must read ONLY `conversation:{cid}:turn:{turn2_id}:events`, never seeing a single Turn 1 event.
- SSE connecting with `cursor="0-0"` BEFORE Turn 1's background task writes `agent.loop.started`: must wait and deliver `agent.loop.started` → chunks → `agent.loop.completed` → `[DONE]` with zero `STREAM_RESET`.
- Submitting Turn 2 immediately after Turn 1 commits `IDLE` while Turn 1's coroutine is still exiting: must succeed with HTTP 202 (NOT 503 `agent_launcher_unavailable`).
- `LoopRecoveryService.recover_all_users()` repairing a stale `Conversation(agent_status='running')` that also has an orphan edge case (no running `Turn` row) without crashing startup.

---

### Task 1: Wire `Turn` Creation into `MessageSubmissionService` & Turn List in `ConversationService`

**Files:**
- Modify: `backend/app/services/message_submission.py:34-276`
- Modify: `backend/app/services/conversations.py:28-172`
- Modify: `backend/app/api/v1/messages.py:40-60`
- Modify: `backend/app/api/v1/conversations.py`
- Test: `backend/tests/integration/http/test_messages.py`
- Test: `backend/tests/integration/http/test_conversations.py`

**Interfaces:**
- Consumes: `TurnRepository`, `TurnRecord`, `CreateTurn` (from P02); `TurnResponse`, `TurnListResponse`, `TurnUsageResponse` (from P01)
- Produces:
  - `MessageSubmissionResult(conversation: ConversationRecord, user_message: MessageRecord, turn: TurnRecord, idempotent_replay: bool)`
  - `MessageSubmissionService(..., provider_name: str, model_name: str)`
  - `ConversationService.list_active_turns(*, user_id: int, conversation_id: int) -> tuple[TurnRecord, ...]`
  - HTTP `GET /api/v1/conversations/{conversation_id}/turns` -> `TurnListResponse`
  - HTTP `POST /api/v1/conversations/{conversation_id}/messages` -> `MessageSubmissionResponse` (including `turn`)

- [ ] **Step 1: Write the failing HTTP submission, idempotency & turn-list tests**

Add to `backend/tests/integration/http/test_messages.py` and `test_conversations.py`:
```python
async def test_submit_message_creates_chained_turns_and_idempotent_replay_returns_same_turn(client: AsyncClient) -> None:
    r1 = await _submit(client, conv_id, "first", client_id_1)
    assert r1.status_code == 202
    t1 = r1.json()["turn"]
    assert t1["turn_no"] == "1" and t1["parent_turn_id"] is None and t1["attempt_no"] == 1 and t1["is_active"] is True

    replay = await _submit(client, conv_id, "first", client_id_1)
    assert replay.status_code == 202
    assert replay.json()["turn"]["id"] == t1["id"]

async def test_list_conversation_turns_enforces_isolation_and_aggregates_total_usage(client: AsyncClient) -> None:
    resp = await client.get(f"/api/v1/conversations/{conv_id}/turns")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 2
    assert body["total_usage"] == {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}
    # Other user receives 404
    assert (await other_client.get(f"/api/v1/conversations/{conv_id}/turns")).status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/integration/http/test_messages.py backend/tests/integration/http/test_conversations.py -k "chained_turns or list_conversation_turns" -v`
Expected: FAIL

- [ ] **Step 3: Implement `MessageSubmissionService`, `ConversationService.list_active_turns`, and routers**

In `_persist_submission`: after creating `user` message, read `latest_turn = await turns.get_latest_active_for_conversation(...)`, allocate `turn_no = await turns.next_turn_no_while_conversation_locked(...)`, call `turns.create_running(..., CreateTurn(turn_no=turn_no, parent_turn_id=latest_turn.id if latest_turn else None, request_message_id=message.id, attempt_no=1, is_active=True, provider=self._provider_name, model=self._model_name))`, then `conversations.mark_running`. On idempotent replay, load `turns.get_active_by_request_message_id(...)`. On launch failure, `_repair_launch_failure` marks both `Turn` and `Conversation` failed. In `api/v1/messages.py` and `api/v1/conversations.py`, pass `turn_id=record.turn_id` to `MessageResponse.from_record(record, turn_id=record.turn_id)` and add `GET /conversations/{conversation_id}/turns` returning `TurnListResponse` with summed `total_usage` (`None` if no turn has usage).

- [ ] **Step 4: Run HTTP tests to verify pass**

Run: `uv run pytest backend/tests/integration/http -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/message_submission.py backend/app/services/conversations.py backend/app/api/v1/messages.py backend/app/api/v1/conversations.py backend/tests/integration/http
git commit -m "feat(api): create turns on message submit and add GET conversation turns endpoint"
```

---

### Task 2: Switch Redis Streams to `turn_id`, Add Cold-Start Wait & Replace `TaskScopedRedisAgentEventSink`

**Files:**
- Modify: `backend/app/services/streaming.py:116-436`
- Modify: `backend/app/api/dependencies.py:183-302`
- Modify: `backend/app/api/v1/events.py:40-97`
- Modify: `backend/app/api/__init__.py`
- Modify: `backend/tests/support/streaming/producer.py`
- Test: `backend/tests/unit/test_streaming.py`
- Test: `backend/tests/integration/test_sse_redis.py`

**Interfaces:**
- Consumes: `BaseAgentEventSinkFactory`, `ConversationStreamState.turn_id`, `TurnRepository.get_latest_active_for_conversation`
- Produces:
  - `_stream_key(conversation_id: int, turn_id: int) -> str` returning `f"conversation:{conversation_id}:turn:{turn_id}:events"`
  - `RedisAgentEventSink(redis, *, conversation_id: int, turn_id: int, event_ttl_seconds: int, stream_maxlen: int)`
  - `RedisAgentEventSinkFactory(BaseAgentEventSinkFactory)` with `for_context(context: AgentExecutionContext) -> BaseAgentEventSink`
  - `ConversationEventStore(redis, *, conversation_id: int, turn_id: int, event_ttl_seconds: int)` (remove `clear()`)
  - `ConversationStreamingService(..., cold_start_max_heartbeats: int = 4)`

- [ ] **Step 1: Write the failing real-Redis barrier tests for F1 cold-start & cross-turn isolation**

Add to `backend/tests/integration/test_sse_redis.py`:
```python
async def test_sse_waits_for_cold_start_turn_stream_instead_of_resetting(redis_client: Redis) -> None:
    sse_subscribed = asyncio.Event()
    # Start SSE on running state with cursor=0-0 BEFORE any XADD to turn:{turn_id}:events
    # Once first XREAD is waiting, producer appends agent.loop.started, chunk, agent.loop.completed, [DONE]
    # Assert: zero agent.stream.reset events; all 4 events delivered in exact order.

async def test_sse_turn_2_never_reads_retained_turn_1_stream(redis_client: Redis) -> None:
    # Write complete Turn 1 events to conversation:{cid}:turn:{t1}:events (DO NOT delete it)
    # Open SSE for state(turn_id=t2, request_message_id=m2, agent_status=RUNNING) with cursor=0-0
    # Append Turn 2 events to conversation:{cid}:turn:{t2}:events
    # Assert: every SSE envelope has turn_id == str(t2); zero Turn 1 events observed.
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/integration/test_sse_redis.py -k "cold_start or retained_turn_1" -v`
Expected: FAIL

- [ ] **Step 3: Implement `turn_id` stream keys, cold-start wait, and `RedisAgentEventSinkFactory`**

1. In `streaming.py`:
   - Scope `_stream_key`, `RedisAgentEventSink`, and `ConversationEventStore` by `(conversation_id, turn_id)`; remove `clear()`.
   - In `_stream`: if `state.turn_id is None`, emit `STREAM_RESET(TERMINAL_STREAM_MISSING)` if applicable and return. If `first_id is None`:
     - If `state.agent_status is AgentStatus.RUNNING and cursor == ZERO_STREAM_ID`: set `awaiting_first_event = True` and fall through into the `while True` `read_after` loop! Track consecutive empty heartbeats while `awaiting_first_event` is True; clear `awaiting_first_event = False` on the first received entry; only emit `STREAM_RESET(STREAM_MISSING)` if `awaiting_first_event` exceeds `cold_start_max_heartbeats` OR if `not awaiting_first_event and not await store.exists()`.
     - Otherwise emit `STREAM_RESET` immediately as before.
   - Include `turn_id=str(state.turn_id)` in `_reset_entry`.
2. In `dependencies.py`:
   - Delete `TaskScopedRedisAgentEventSink` and replace with `RedisAgentEventSinkFactory(BaseAgentEventSinkFactory)`.
   - Update `RepositoryConversationStreamAccess.get_stream_state` to read `latest_turn = await TurnRepository(session).get_latest_active_for_conversation(user_id, conversation_id)` for `turn_id` and `request_message_id`.

- [ ] **Step 4: Run streaming unit & real-Redis integration tests**

Run: `uv run pytest backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/streaming.py backend/app/api/dependencies.py backend/app/api/v1/events.py backend/app/api/__init__.py backend/tests/support/streaming backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py
git commit -m "feat(streaming): isolate Redis streams by turn_id and wait for cold-start"
```

---

### Task 3: Update `TaskRegistry`, `LoopRecoveryService`, `main.py` & Full Backend Vertical Integration

**Files:**
- Modify: `backend/app/services/task_registry.py:41-94`
- Modify: `backend/app/services/loop_recovery.py:24-106`
- Modify: `backend/app/main.py:108-245`
- Test: `backend/tests/services/test_task_registry.py`
- Test: `backend/tests/services/test_loop_recovery.py`
- Test: `backend/tests/integration/phase1_backend/test_vertical.py`
- Test: `backend/tests/smoke/test_app.py`

**Interfaces:**
- Consumes: `AgentRunner.run(..., on_before_complete=...)` (from P04), `TurnRepository.list_all_running_for_recovery` (from P02), `resolve_stream_usage` (from P03), `RedisAgentEventSinkFactory` (from Task 2)
- Produces:
  - `TaskRegistry(runner: AgentRunner, *, shutdown_timeout_seconds: float = 10.0)` with `_active_tasks: dict[int, asyncio.Task[None]]` and `_draining_tasks: set[asyncio.Task[None]]`
  - `LoopRecoveryService` querying `turns(turn_status='running')` directly

- [ ] **Step 1: Write the failing TaskRegistry, LoopRecovery & vertical race-elimination tests**

Add tests to `backend/tests/services/test_task_registry.py`, `test_loop_recovery.py`, and `backend/tests/integration/phase1_backend/test_vertical.py`:
```python
async def test_task_registry_allows_next_turn_after_on_before_complete_and_bounds_shutdown() -> None:
    # Verify on_before_complete moves task from _active_tasks to _draining_tasks so start(next_req) succeeds
    # Verify shutdown(timeout_seconds=0.05) returns cleanly when a task ignores cancellation instead of hanging.

async def test_loop_recovery_repairs_running_turns_without_scanning_messages(pg_session_factory: AsyncSessionFactory) -> None:
    # Seed running Turn + unmatched tool call, plus orphan Conversation(agent_status='running') with no running Turn
    # Run LoopRecoveryService.recover_all_users() -> both repaired cleanly to FAILED("server_restarted").

async def test_vertical_back_to_back_two_turns_with_usage_and_zero_reset_or_503(...) -> None:
    # Run full FastAPI + real PG + real Redis vertical test: Turn 1 (2 model steps + tool + usage) -> immediately submit Turn 2
    # Assert: Turn 2 returns 202 (never 503), SSE delivers both turns cleanly with zero STREAM_RESET,
    # GET /conversations/{id}/turns returns both turns with accurate cumulative usage.
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/services backend/tests/integration/phase1_backend -k "on_before_complete or repairs_running_turns or back_to_back_two_turns" -v`
Expected: FAIL

- [ ] **Step 3: Implement `TaskRegistry`, `LoopRecoveryService`, and `main.py` wiring**

1. In `TaskRegistry`:
   - Track `_active_tasks: dict[int, asyncio.Task[None]]` and `_draining_tasks: set[asyncio.Task[None]]`.
   - Pass `on_before_complete` to `self._runner.run(context, on_before_complete=...)` which pops `conversation_id` from `_active_tasks` if it points to the current task and adds the task to `_draining_tasks`; `_on_done` removes from both and logs unexpected exceptions.
   - In `shutdown()`: cancel all tasks in `set(_active_tasks.values()) | _draining_tasks`, await `asyncio.wait_for(asyncio.gather(..., return_exceptions=True), timeout=self._shutdown_timeout_seconds)`, log warning on `TimeoutError` and clear sets.
2. In `LoopRecoveryService`:
   - Query `TurnRepository.list_all_running_for_recovery()` / `list_running_for_recovery(user_id)` directly and call `self._persistence.fail_and_repair(AgentExecutionContext(...), "server_restarted", ...)`.
   - Fallback check: for any `Conversation(agent_status='running')` left without a running `Turn`, call `conversations.mark_failed(..., error_code="server_restarted", ...)` so startup never crashes on legacy/orphan data.
3. In `main.py`:
   - Wire `resolve_stream_usage(...)` into `_provider_config`, `RedisAgentEventSinkFactory` into `AgentRunner`, `context_message_limit` into `RepositoryMessagePersistence`, and `provider`/`model` into `MessageSubmissionService` dependency wiring.

- [ ] **Step 4: Run full backend verification suite**

Run:
```bash
uv run ruff check backend
uv run mypy backend/app
uv run pytest
```
Expected: All backend tests, Ruff, and mypy strict PASS.

- [ ] **Step 5: Commit & Record Handoff**

```bash
git add backend/app/services backend/app/api backend/app/main.py backend/tests
git commit -m "feat(backend): wire Turn submission, TaskRegistry drain, recovery, and vertical integration"
```

## 验收与交接

- 待 P05 完成后回填：实际运行的 `ruff` / `mypy` / `pytest` 命令与通过数量、最终 `GET /api/v1/conversations/{id}/turns` 与 `POST /messages` 响应样例，供 P07 验收。
