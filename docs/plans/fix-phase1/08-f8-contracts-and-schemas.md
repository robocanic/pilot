# fix-phase1 / Plan 08: F8 Contracts, Shared Models & Schemas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Freeze all v2.0 F8 Turn-First HTTP and SSE contract revisions in `docs/contracts/phase1/`, update Agent domain ports/models for turn-scoped streaming and enriched terminal summaries, and implement the strict Pydantic v2 HTTP/SSE schemas so P09 (DB) and P11 (Frontend) can execute in parallel with zero interface drift.

**Architecture:** Treat `docs/contracts/phase1/` and the shared Pydantic/ABC boundary (`backend/app/agent/models.py`, `backend/app/agent/contracts.py`, `backend/app/schemas/*`) as the single frozen source of truth. Remove legacy flat-message submission and session-level SSE fields cleanly rather than carrying dual-track compatibility fields.

**Tech Stack:** Python 3.12, Pydantic v2, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v2.0 §8 F8)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P07 已完成（`fix-phase1` v1.0 基线）
- **并行性**：不可并行；Wave 6 独占入口，P09 与 P11 等待本 Plan 交接后启动。
- **独占路径**：
  - `docs/specs/phase1/SPEC.md`
  - `docs/contracts/phase1/**`
  - `backend/app/agent/models.py`
  - `backend/app/agent/contracts.py`
  - `backend/app/agent/__init__.py`
  - `backend/app/schemas/**`
  - `backend/tests/agent/test_contracts.py`、`backend/tests/agent/fixtures/contract_trace.py`、`backend/tests/unit/api/test_contracts.py`
- **禁止项**：不新增 DB 模型或 Alembic 迁移（归属 P09）；不改 `runner.py`/Services/Routers（归属 P10）；不改前端代码（归属 P11）；不得使用 `Any` 或裸 `# type: ignore`。

## Global Constraints

- All API and Agent domain models use `extra="forbid"` and `frozen=True` (`AGENTS.md` §3).
- Unified submit endpoint is `POST /api/v1/conversations` (`202 Accepted`) with optional `conversation_id` and `title`; supplying both non-null `conversation_id` and non-null `title` MUST fail validation (`422`) (`SPEC.md` §8.4).
- `ConversationResponse` removes `events_url` and adds `active_turn_id: EntityId | None`; `conversations` DB columns (`agent_status`, `last_error`) remain intact (`SPEC.md` §8.4).
- `GET /api/v1/conversations/{id}/turns` uses `DEFAULT_TURN_PAGE_SIZE = 20`, `MAX_TURN_PAGE_SIZE = 50`, SHA-256 opaque cursor `{"version": 1, "kind": "turn", "before_turn_no": <int>}`, embeds `user_message` and `final_message` only, and omits `total_usage` (`SPEC.md` §8.4).
- `GET /api/v1/conversations/{id}/messages` requires `1..50` `turn_id` values and returns `TurnMessagesResponse { items: TurnStepMessageResponse[] }` (`SPEC.md` §8.4).
- SSE route is `GET /api/v1/conversations/{id}/turns/{turn_id}/events`; `AgentEventEnvelope` omits `request_message_id`; `PublicMessage` matches `TurnStepMessageResponse` (`id`, `turn_id`, `sequence_no`, `role`, `content`, `tool_calls`, `tool_call_id`, `created_at`); `LoopCompletedData` and `LoopFailedData` include `model_calls`, `tool_calls`, `first_token_at`, `finished_at` (`SPEC.md` §8.5).

## Review Focus

- `ConversationSubmitRequest` rejecting simultaneous non-null `conversation_id` and non-null `title`, blank `content`, or blank `title`.
- `TurnStepMessageResponse` / `PublicMessage` rejecting `tool` messages without `tool_call_id` or with `tool_calls`, and `TurnResponse` rejecting a `final_message` whose `role != "assistant"` or `tool_calls is not None`.
- `decode_turn_cursor` rejecting tampered checksums, `before_turn_no <= 0`, or old `kind == "message"` / `kind == "conversation"` tokens.
- `AgentEventEnvelope` rejecting unknown `request_message_id` (proving `extra="forbid"` cleanly dropped the legacy field) and `LoopCompletedData` / `LoopFailedData` rejecting negative `model_calls` or `tool_calls`.
- `TurnListResponse` rejecting legacy `total_usage` key (proving `extra="forbid"` cleanly removed conversation-level total usage).

---

### Task 1: Revise Phase 1 SPEC & Freeze F8 Contracts / Golden Fixtures

**Files:**
- Modify: `docs/specs/phase1/SPEC.md`
- Modify: `docs/contracts/phase1/decisions.md`
- Modify: `docs/contracts/phase1/http-golden.json`
- Modify: `docs/contracts/phase1/sse-golden.json`
- Modify: `docs/contracts/phase1/agent-trace-golden.json`
- Test: `backend/tests/agent/test_contracts.py`

**Interfaces:**
- Consumes: `docs/specs/fix-phase1/SPEC.md` v2.0 §8
- Produces: Frozen JSON golden fixtures for `conversation_detail` (with `active_turn_id`, without `events_url`), `turn_accepted` (unified `POST /api/v1/conversations` `202` returning `{ conversation, turn }`), `turn_list` (paginated `{ items, next_cursor, has_more, active_turn_id }`, no `total_usage`, each item with `user_message`, `final_message`, `events_url`), `turn_messages` (`{ items }` with `turn_id` + `created_at`), and updated SSE envelopes without `request_message_id` and with enriched `loop_completed` / `loop_failed` fields.

- [ ] **Step 1: Write failing golden-fixture assertions in `backend/tests/agent/test_contracts.py`**

Add/update a golden-shape test asserting:
```python
def test_f8_golden_fixtures_define_turn_first_contract() -> None:
    http_golden = _load_json("http-golden.json")
    sse_golden = _load_json("sse-golden.json")
    assert "events_url" not in http_golden["conversation_detail"]
    assert "active_turn_id" in http_golden["conversation_detail"]
    assert "turn_accepted" in http_golden
    assert "user_message" not in http_golden["turn_accepted"]
    assert "user_message" in http_golden["turn_accepted"]["turn"]
    assert "final_message" in http_golden["turn_accepted"]["turn"]
    assert http_golden["turn_accepted"]["turn"]["events_url"] == "/api/v1/conversations/123/turns/789/events"
    assert "total_usage" not in http_golden["turn_list"]
    assert set(http_golden["turn_list"].keys()) == {"items", "next_cursor", "has_more", "active_turn_id"}
    assert "turn_messages" in http_golden
    assert http_golden["turn_messages"]["items"][0]["turn_id"] == "789"
    for key in ("assistant_persisted", "tool_persisted", "loop_completed", "loop_failed", "stream_reset"):
        assert "request_message_id" not in sse_golden[key]
    assert sse_golden["loop_completed"]["data"]["model_calls"] == 2
    assert sse_golden["loop_completed"]["data"]["tool_calls"] == 1
    assert sse_golden["loop_completed"]["data"]["finished_at"] == "2026-07-25T12:00:03Z"
    assert sse_golden["loop_failed"]["data"]["finished_at"] == "2026-07-25T12:00:03Z"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/agent/test_contracts.py::test_f8_golden_fixtures_define_turn_first_contract -v`
Expected: FAIL (`AssertionError` / `KeyError` on legacy fixture structure).

- [ ] **Step 3: Update `docs/specs/phase1/SPEC.md` and `docs/contracts/phase1/*`**

1. Add a brief dated v2.0 F8 amendment note in `docs/specs/phase1/SPEC.md` and `docs/contracts/phase1/decisions.md` documenting: unified `POST /api/v1/conversations`, paginated `GET /turns` (no `total_usage`, `user_message` + `final_message`), batch `GET /messages?turn_id=...`, `GET /turns/{turn_id}`, per-turn SSE `GET /turns/{turn_id}/events`, enriched terminal events, and user-scoped `uq_messages_user_client_message`.
2. Update `http-golden.json`, `sse-golden.json`, and `agent-trace-golden.json` to match SPEC §8.4 and §8.5 verbatim.

- [ ] **Step 4: Run golden-fixture test to verify it passes**

Run: `uv run pytest backend/tests/agent/test_contracts.py::test_f8_golden_fixtures_define_turn_first_contract -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add docs/specs/phase1/SPEC.md docs/contracts/phase1 backend/tests/agent/test_contracts.py
git commit -m "docs(contracts): freeze F8 Turn-First HTTP and SSE contracts"
```

---

### Task 2: Update Agent Domain Models & Runtime Ports (`models.py`, `contracts.py`)

**Files:**
- Modify: `backend/app/agent/models.py`
- Modify: `backend/app/agent/contracts.py`
- Modify: `backend/app/agent/__init__.py`
- Test: `backend/tests/agent/test_contracts.py`

**Interfaces:**
- Consumes: `TurnStatus`, `TurnUsage`, `AgentExecutionContext` in `backend/app/agent/models.py`
- Produces:
  - `PersistedMessage.created_at: datetime | None = None` (UTC timestamp populated by persistence for `PublicMessage`)
  - `TurnTerminalSummary(FrozenModel)`: `turn_status: TurnStatus`, `final_message_id: int | None`, `model_calls: int`, `tool_calls: int`, `usage: TurnUsage | None`, `first_token_at: datetime | None`, `finished_at: datetime`, `error_code: str | None = None`, `error_message: str | None = None`
  - `TurnStreamState(FrozenModel)`: `user_id: int`, `conversation_id: int`, `turn_id: int`, `turn_status: TurnStatus` (replaces `ConversationStreamState`)
  - `BaseMessagePersistence.complete_turn(context, *, final_message_id: int, first_token_at: datetime | None = None, finished_at: datetime | None = None) -> TurnTerminalSummary`
  - `BaseMessagePersistence.fail_and_repair(context, code: str, message: str, *, first_token_at: datetime | None = None) -> TurnTerminalSummary | None`
  - `BaseConversationStreamAccess.get_turn_stream_state(user_id: int, conversation_id: int, turn_id: int) -> TurnStreamState | None`

- [ ] **Step 1: Write failing unit tests for `TurnTerminalSummary` and `TurnStreamState`**

Add tests in `backend/tests/agent/test_contracts.py` verifying:
- `TurnTerminalSummary` validates completed vs failed shape (`model_calls >= 0`, `tool_calls >= 0`, non-null `finished_at`).
- `TurnStreamState` requires positive `user_id`, `conversation_id`, `turn_id` and valid `TurnStatus`.
- `PersistedMessage` accepts optional `created_at: datetime | None`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/agent/test_contracts.py -k "turn_terminal_summary or turn_stream_state" -v`
Expected: FAIL (`ImportError`).

- [ ] **Step 3: Implement model and port updates**

Update `backend/app/agent/models.py`, `backend/app/agent/contracts.py`, and re-exports in `backend/app/agent/__init__.py` with the exact signatures listed in **Interfaces** above. Keep `ConversationStreamState` removed cleanly (replace all imports in P10). Note: temporarily check if any P08-scoped test imports `ConversationStreamState` and update those imports.

- [ ] **Step 4: Run targeted tests and mypy on `backend/app/agent/models.py` and `contracts.py`**

Run: `uv run pytest backend/tests/agent/test_contracts.py -k "turn_terminal_summary or turn_stream_state" -v && uv run ruff check backend/app/agent/models.py backend/app/agent/contracts.py backend/app/agent/__init__.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/agent/models.py backend/app/agent/contracts.py backend/app/agent/__init__.py backend/tests/agent/test_contracts.py
git commit -m "feat(agent): add TurnTerminalSummary, TurnStreamState, and updated persistence ports"
```

---

### Task 3: Implement F8 HTTP & SSE Pydantic Schemas (`backend/app/schemas/`)

**Files:**
- Modify: `backend/app/schemas/common.py`
- Modify: `backend/app/schemas/conversation.py`
- Modify: `backend/app/schemas/turn.py`
- Modify: `backend/app/schemas/message.py`
- Modify: `backend/app/schemas/sse.py`
- Modify: `backend/app/schemas/__init__.py`
- Modify: `backend/tests/agent/fixtures/contract_trace.py`
- Test: `backend/tests/agent/test_contracts.py`, `backend/tests/unit/api/test_contracts.py`

**Interfaces:**
- Consumes: `TurnStatus`, `TurnUsage`, `PersistedToolCall`, `MessageRole`
- Produces:
  - `common.py`: `DEFAULT_TURN_PAGE_SIZE = 20`, `MAX_TURN_PAGE_SIZE = 50`, `encode_turn_cursor(before_turn_no: int) -> str`, `decode_turn_cursor(token: str) -> int` (removes `encode_message_cursor` / `decode_message_cursor`)
  - `conversation.py`: `ConversationSubmitRequest(conversation_id: EntityId | None = None, content: str, client_message_id: UUID, title: str | None = None)`, `ConversationResponse` (no `events_url`, adds `active_turn_id: EntityId | None`, `.from_record(record, *, active_turn_id: int | None = None)`)
  - `turn.py`: `TurnUserMessageResponse`, `TurnStepMessageResponse`, `TurnResponse` (with `events_url`, `user_message`, `final_message`), `TurnListResponse(items, next_cursor, has_more, active_turn_id)`, `TurnSubmissionResponse(conversation, turn)`, `TurnMessagesResponse(items)`
  - `sse.py`: `PublicMessage(id, turn_id, sequence_no, role, content, tool_calls, tool_call_id, created_at)`, `AgentEventEnvelope` (no `request_message_id`), `LoopCompletedData(final_message_id, usage, model_calls, tool_calls, first_token_at, finished_at)`, `LoopFailedData(code, message, usage, model_calls, tool_calls, first_token_at, finished_at)`

- [ ] **Step 1: Write failing schema & Review Focus tests**

Update `backend/tests/unit/api/test_contracts.py` and `backend/tests/agent/test_contracts.py` to assert all golden fixtures validate against the new Pydantic schemas AND cover all 5 Review Focus edge cases:
1. `ConversationSubmitRequest` rejects `conversation_id="123"` + `title="custom"`, blank `content`, and blank `title`.
2. `TurnStepMessageResponse` rejects invalid assistant/tool shapes; `TurnResponse` rejects `final_message` with `role="tool"` or non-null `tool_calls`.
3. `decode_turn_cursor` round-trips positive `before_turn_no` and rejects tampered checksums, `0`, and `kind="conversation"` tokens.
4. `AgentEventEnvelope` rejects legacy `request_message_id`; `LoopCompletedData` and `LoopFailedData` reject negative `model_calls`/`tool_calls`.
5. `TurnListResponse` rejects legacy `total_usage` key.

- [ ] **Step 2: Run contract tests to verify they fail**

Run: `uv run pytest backend/tests/agent/test_contracts.py backend/tests/unit/api/test_contracts.py -v`
Expected: FAIL on missing/changed schemas.

- [ ] **Step 3: Implement all F8 schema updates and contract trace fixture**

Update `common.py`, `conversation.py`, `turn.py`, `message.py` (keep minimal re-exports or remove unused `MessageCreate`/`MessageListResponse`/`MessageSubmissionResponse` cleanly; keep `MessageResponse` only if still referenced before P10, or move cleanly to `turn.py`), `sse.py`, `__init__.py`, and `backend/tests/agent/fixtures/contract_trace.py`.

- [ ] **Step 4: Run contract tests and lint**

Run: `uv run pytest backend/tests/agent/test_contracts.py backend/tests/unit/api/test_contracts.py -v && uv run ruff check backend/app/schemas backend/tests/agent/test_contracts.py backend/tests/unit/api/test_contracts.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/schemas backend/tests/agent/test_contracts.py backend/tests/agent/fixtures/contract_trace.py backend/tests/unit/api/test_contracts.py
git commit -m "feat(schemas): implement F8 Turn-First HTTP, cursor, and SSE schemas"
```

---

## Verification & Handoff

- Targeted checks: `uv run pytest backend/tests/agent/test_contracts.py backend/tests/unit/api/test_contracts.py -v` and `uv run ruff check backend/app/schemas backend/app/agent/models.py backend/app/agent/contracts.py`.
- Note: Full `mypy backend/app` and full `pytest` will turn green once P09 and P10 adapt DB/Runtime/Services/Routers to the updated ports and schemas.
- Handoff to **P09** and **P11**: All F8 golden fixtures, cursor encoding, HTTP request/response shapes, and SSE envelope fields are now frozen.
