# fix-phase1 / Plan 10: F8 AgentRunner, Services, Per-Turn SSE & HTTP Routers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Switch the entire backend runtime, persistence middleware, streaming service, business services, and FastAPI routers over to F8 Turn-First contracts: enriched terminal SSE events without `request_message_id`, fixed-`turn_id` SSE streaming (`GET .../turns/{turn_id}/events`), unified `POST /api/v1/conversations` (create+first-turn and follow-up turn), reverse-paginated `GET /turns`, single-turn `GET /turns/{turn_id}`, and batch `GET /messages?turn_id=...`.

**Architecture:** Preserve strict layer direction (`Router -> Service -> Repository/Port -> Adapter`). `AgentRunner` emits enriched `agent.loop.completed` / `agent.loop.failed` payloads whose `finished_at` matches PG; `ConversationStreamingService` binds to one fixed `(conversation_id, turn_id)` and drops the cross-turn switch branch; `MessageSubmissionService` handles both new-conversation and existing-conversation submissions atomically; `ConversationService` provides single-transaction paginated turns (with `user_message` + `final_message`, no `total_usage`) and batch step messages; legacy `POST .../messages` and session-level `/events` routes are removed.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy async, PostgreSQL 16, Redis Streams, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v2.0 §8.4–§8.5)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P08 与 P09 已完成
- **并行性**：Wave 8（独占后端运行态、服务层、SSE 与 HTTP 路由）。
- **独占路径**：
  - `backend/app/agent/runner.py`
  - `backend/app/agent/middleware/message_persistence.py`
  - `backend/app/services/streaming.py`、`backend/app/services/message_submission.py`、`backend/app/services/conversations.py`、`backend/app/services/loop_recovery.py`
  - `backend/app/api/dependencies.py`、`backend/app/api/router.py`、`backend/app/api/v1/**`
  - `backend/app/main.py`
  - `backend/tests/agent/test_agent_runner_*.py`、`backend/tests/unit/test_message_persistence.py`、`backend/tests/unit/test_streaming.py`、`backend/tests/integration/test_sse_redis.py`、`backend/tests/integration/http/**`、`backend/tests/integration/phase1_backend/**`、`backend/tests/services/**`、`backend/tests/smoke/test_app.py`、`backend/tests/support/streaming/**`
- **禁止项**：不修改 DB 迁移/ORM（归属 P09）；不修改前端代码（归属 P11）；不得保留旧 `POST /conversations/{id}/messages` 或 `GET /conversations/{id}/events` 路由；不得使用 `Any` 或裸 `# type: ignore`。

## Global Constraints

- `AgentEventEnvelope` omits `request_message_id`; `PublicMessage` includes `id`, `turn_id`, `sequence_no`, `role`, `content`, `tool_calls`, `tool_call_id`, `created_at` (`SPEC.md` §8.5).
- `LoopCompletedData` and `LoopFailedData` include `model_calls`, `tool_calls`, `first_token_at`, `finished_at`; on success, the same UTC `finished_at` is written to both `LoopCompletedData` and `complete_turn(..., finished_at=finished_at)`; on failure, `fail_and_repair` commits PG first and returns `TurnTerminalSummary` used to build `LoopFailedData` (`SPEC.md` §8.5).
- `POST /api/v1/conversations` (`202`) handles both `conversation_id is None` (create+first turn) and `conversation_id is not None` (append turn); `conversation_id + title` together returns `422`; cross-conversation or deleted-conversation `client_message_id` reuse returns `409 client_message_id_conflict` (`SPEC.md` §8.4).
- `GET /api/v1/conversations/{id}/turns` returns `items` in `turn_no ASC` order, `next_cursor`, `has_more`, `active_turn_id`, and NO `total_usage`; embeds `user_message` and `final_message` only (`SPEC.md` §8.4).
- `GET /api/v1/conversations/{id}/messages` requires `1..50` `turn_id` query parameters and returns step messages ordered by `sequence_no ASC` with tenant + conversation isolation (`SPEC.md` §8.4).
- `GET /api/v1/conversations/{id}/turns/{turn_id}/events` streams only that fixed `turn_id` and preserves the 25ms bounded `[DONE]` drain + monotonic heartbeat gating (`SPEC.md` §8.5).

## Review Focus

- `POST /api/v1/conversations` with `conversation_id=None` + duplicate `client_message_id` returning `202` idempotent replay without creating a second conversation or launching a second agent loop, while reusing a `client_message_id` from a deleted or different conversation returns `409 client_message_id_conflict`.
- `POST /api/v1/conversations` failing at `launcher.start()` on the new-conversation branch repairing BOTH the newly created `Turn` and `Conversation` to `failed` (`agent_launcher_unavailable`) and returning `503`.
- `GET /api/v1/conversations/{id}/turns` paginating cleanly across 3+ pages (e.g., 25 turns with `limit=10` → turns `16..25`, `6..15`, `1..5`) with zero duplicates/gaps and `has_more=False, next_cursor=None` on the final page.
- `GET /api/v1/conversations/{id}/messages?turn_id=<other_conv_turn>` returning empty `items` (never leaking another conversation's or user's messages), and omitting `turn_id` or passing 51 `turn_id`s returning `422`.
- `GET /api/v1/conversations/{id}/turns/{turn_id}/events` returning `404` when `turn_id` belongs to another conversation or is soft-deleted, and never switching streams when a newer turn starts on the same conversation.

---

### Task 1: Update `RepositoryMessagePersistence` & `AgentRunner` for Enriched Terminal Events

**Files:**
- Modify: `backend/app/agent/middleware/message_persistence.py`
- Modify: `backend/app/agent/runner.py`
- Modify: `backend/app/services/loop_recovery.py`
- Test: `backend/tests/agent/test_agent_runner_integration.py`, `backend/tests/agent/test_agent_runner_failures.py`, `backend/tests/unit/test_message_persistence.py`, `backend/tests/services/test_loop_recovery.py`

**Interfaces:**
- Consumes: `TurnTerminalSummary`, `PersistedMessage.created_at`, updated `BaseMessagePersistence` (P08), `TurnRepository.mark_completed(..., finished_at=...)` (P09)
- Produces:
  - `RepositoryMessagePersistence.persist_assistant` / `persist_tool_result` populating `PersistedMessage.created_at` from the persisted `MessageRecord`.
  - `RepositoryMessagePersistence.complete_turn(..., finished_at: datetime | None = None) -> TurnTerminalSummary`
  - `RepositoryMessagePersistence.fail_and_repair(...) -> TurnTerminalSummary | None`
  - `AgentRunner.run` emitting `AgentEventEnvelope` (without `request_message_id`), `PublicMessage` (with `created_at` & `turn_id`), `LoopCompletedData` (with `model_calls`, `tool_calls`, `first_token_at`, `finished_at` matching `complete_turn`), and `LoopFailedData` (populated from `TurnTerminalSummary`).

- [ ] **Step 1: Write failing runner & persistence tests**

Update `backend/tests/agent/test_agent_runner_integration.py`, `test_agent_runner_failures.py`, and `backend/tests/unit/test_message_persistence.py` to assert:
- Emitted `agent.message.persisted` contains `turn_id` and `created_at` on `message`, and envelope has no `request_message_id`.
- Emitted `agent.loop.completed` contains exact `model_calls`, `tool_calls`, `first_token_at`, and `finished_at`, and `complete_turn` persists the identical `finished_at`.
- Emitted `agent.loop.failed` contains `model_calls`, `tool_calls`, `first_token_at`, `finished_at`, and cumulative `usage` returned by `fail_and_repair`.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/agent/test_agent_runner_integration.py backend/tests/agent/test_agent_runner_failures.py backend/tests/unit/test_message_persistence.py backend/tests/services/test_loop_recovery.py -v`
Expected: FAIL

- [ ] **Step 3: Implement persistence, runner, and recovery updates**

Track `model_calls` and `tool_calls` (or read from `MessagePersistenceMiddleware` / `TurnRecord`) so `AgentRunner` knows exact counts before emitting `agent.loop.completed`, capture `finished_at = self._clock.now()`, pass `finished_at` to both `LoopCompletedData` and `complete_turn`, and update `fail_and_repair` + `LoopRecoveryService` for `TurnTerminalSummary | None`.

- [ ] **Step 4: Run targeted tests**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/agent/test_agent_runner_integration.py backend/tests/agent/test_agent_runner_failures.py backend/tests/unit/test_message_persistence.py backend/tests/services/test_loop_recovery.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/agent/middleware/message_persistence.py backend/app/agent/runner.py backend/app/services/loop_recovery.py backend/tests/agent/test_agent_runner_integration.py backend/tests/agent/test_agent_runner_failures.py backend/tests/unit/test_message_persistence.py backend/tests/services/test_loop_recovery.py
git commit -m "feat(agent): emit enriched Turn terminal metadata and turn-scoped SSE envelopes"
```

---

### Task 2: Switch `ConversationStreamingService` & Events Router to Fixed `turn_id`

**Files:**
- Modify: `backend/app/services/streaming.py`
- Modify: `backend/app/api/dependencies.py`
- Modify: `backend/app/api/v1/events.py`
- Modify: `backend/tests/support/streaming/producer.py`
- Test: `backend/tests/unit/test_streaming.py`, `backend/tests/integration/test_sse_redis.py`

**Interfaces:**
- Consumes: `TurnStreamState`, `BaseConversationStreamAccess.get_turn_stream_state` (P08), `TurnRepository.get_turn_stream_state` (P09)
- Produces:
  - `RepositoryConversationStreamAccess.get_turn_stream_state(user_id, conversation_id, turn_id) -> TurnStreamState | None`
  - `ConversationStreamingService.get_state(*, user_id: int, conversation_id: int, turn_id: int) -> TurnStreamState | None`
  - `ConversationStreamingService.stream(*, state: TurnStreamState, cursor: RedisStreamId, passive_session_is_valid=None) -> AsyncIterator[str]`
  - Route `GET /api/v1/conversations/{conversation_id}/turns/{turn_id}/events` (removes `GET /api/v1/conversations/{conversation_id}/events`)

- [ ] **Step 1: Write failing unit & real-Redis SSE tests**

Update `backend/tests/unit/test_streaming.py` and `backend/tests/integration/test_sse_redis.py` to test:
- Route `/api/v1/conversations/{cid}/turns/{tid}/events` returns `200 text/event-stream` for owned turn and `404` for wrong conversation / wrong user / deleted turn; old `/api/v1/conversations/{cid}/events` returns `404`.
- Fixed `turn_id` stream stays locked to `turn_id` even when a newer turn starts on the same conversation.
- Cold-start (`TurnStatus.RUNNING` + `0-0`), 25ms bounded `[DONE]` drain on `TurnStatus.COMPLETED`, terminal check on `TurnStatus.FAILED`, and `agent.stream.reset` (without `request_message_id`) all pass.

- [ ] **Step 2: Run streaming tests to verify they fail**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py -v`
Expected: FAIL

- [ ] **Step 3: Implement fixed-`turn_id` streaming service, access adapter, and events router**

Refactor `ConversationStreamingService._stream` to operate strictly on `TurnStreamState` (`turn_status` instead of `agent_status`, removing the `latest.turn_id != target_turn_id` branch), update `_reset_entry` to omit `request_message_id`, update `RepositoryConversationStreamAccess` in `dependencies.py`, and change route path in `events.py` to `/conversations/{conversation_id}/turns/{turn_id}/events`.

- [ ] **Step 4: Run streaming tests**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/streaming.py backend/app/api/dependencies.py backend/app/api/v1/events.py backend/tests/support/streaming/producer.py backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py
git commit -m "feat(streaming): bind SSE route and service directly to turn_id"
```

---

### Task 3: Unified `MessageSubmissionService`, Paginated `ConversationService` & F8 HTTP Routers

**Files:**
- Modify: `backend/app/services/message_submission.py`
- Modify: `backend/app/services/conversations.py`
- Modify: `backend/app/api/v1/conversations.py`
- Remove: `backend/app/api/v1/messages.py` (fold `GET /conversations/{id}/messages?turn_id=...` into `conversations.py` or keep slim router—ensure `POST /conversations/{id}/messages` is gone)
- Modify: `backend/app/api/v1/__init__.py`
- Modify: `backend/app/api/router.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/integration/http/test_conversations.py`, `backend/tests/integration/http/test_messages.py`, `backend/tests/integration/phase1_backend/test_vertical.py`, `backend/tests/smoke/test_app.py`

**Interfaces:**
- Consumes: P08 schemas (`ConversationSubmitRequest`, `TurnSubmissionResponse`, `TurnListResponse`, `TurnResponse`, `TurnMessagesResponse`, `encode_turn_cursor`, `decode_turn_cursor`) and P09 repository methods.
- Produces:
  - `MessageSubmissionService.submit(*, user_id: int, conversation_id: int | None, content: str, client_message_id: UUID, title: str | None = None) -> TurnSubmissionResult`
  - `ConversationService.get_with_active_turn(user_id, conversation_id) -> ConversationWithActiveTurn`
  - `ConversationService.list_active_turns_page(user_id, conversation_id, *, before_turn_no: int | None, limit: int) -> TurnDetailPage`
  - `ConversationService.get_turn_detail(user_id, conversation_id, turn_id) -> TurnDetailRecord`
  - `ConversationService.list_step_messages_for_turns(user_id, conversation_id, turn_ids: Sequence[int]) -> tuple[MessageRecord, ...]`
  - Public HTTP surface matching SPEC §8.4 verbatim (and verified by OpenAPI path whitelist test).

- [ ] **Step 1: Write failing HTTP, vertical & OpenAPI tests**

Update `test_conversations.py`, `test_messages.py`, `test_vertical.py`, and `test_app.py` to test:
1. `POST /api/v1/conversations` new conversation (`202`, auto-derived & explicit title, `active_turn_id == turn.id`), follow-up turn (`202` with `conversation_id`), `422` when both `conversation_id` and `title` passed, idempotent `202` replay on both branches, `409 client_message_id_conflict` across conversations / deleted conversations, `409 conversation_agent_busy`, `429` quota, `503` launch-failure repair on new conversation.
2. `GET /api/v1/conversations/{id}/turns` multi-page reverse pagination (`turn_no ASC` per page, `has_more`, `next_cursor`, `active_turn_id`, `user_message` + `final_message` present, no `total_usage`, `422` invalid cursor / limit > 50).
3. `GET /api/v1/conversations/{id}/turns/{turn_id}` single turn & `404` isolation.
4. `GET /api/v1/conversations/{id}/messages?turn_id=...` batch step messages (`sequence_no ASC`), cross-conversation `turn_id` returns empty, missing or >50 `turn_id` returns `422`.
5. OpenAPI whitelist & 404/405 checks confirming `POST /conversations/{id}/messages` and `GET /conversations/{id}/events` no longer exist.

- [ ] **Step 2: Run HTTP/vertical/smoke tests to verify they fail**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/integration/http backend/tests/integration/phase1_backend backend/tests/smoke -v`
Expected: FAIL

- [ ] **Step 3: Implement service & router refactoring**

Implement unified `MessageSubmissionService.submit`, update `ConversationService` (remove empty `create()` and flat `list_messages()`), wire `conversations.py` / `router.py` / `main.py`, and remove legacy `POST /conversations/{id}/messages`.

- [ ] **Step 4: Run full backend verification suite**

Run:
```bash
uv run ruff check backend
uv run mypy backend/app
ALL_PROXY="" all_proxy="" uv run pytest -q
```
Expected: All ruff checks pass, `mypy backend/app` 0 issues, all backend pytest tests pass!

- [ ] **Step 5: Commit**

```bash
git add backend/app backend/tests
git commit -m "feat(api): switch backend services and HTTP routes to F8 Turn-First contracts"
```

---

## Verification & Handoff

- Full backend gates (`uv run ruff check backend`, `uv run mypy backend/app`, `ALL_PROXY="" all_proxy="" uv run pytest -q`) must be 100% green before handoff.
- Handoff to **P12**: Backend completely serves the frozen F8 Turn-First HTTP and SSE contracts.
