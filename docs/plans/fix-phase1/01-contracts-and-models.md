# fix-phase1 / Plan 01: Contracts, Config & Shared Models Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Freeze all Phase 1 maintenance contract revisions (`Turn`, `TurnUsage`, `turn_id` Redis Stream isolation, F2 terminal ordering, F3 `invalid_tool_calls` Option A, `stream_usage` config) and update shared backend config, agent domain models/ports, Pydantic schemas, and shared test fakes.

**Architecture:** Treat `docs/contracts/phase1/` and the shared Pydantic/ABC layer (`backend/app/agent/models.py`, `contracts.py`, `backend/app/schemas/*`) as the single frozen source of truth before any DB, runtime, service, or frontend plan starts. Keep all new fields strongly typed with `extra="forbid"`, zero `Any`, and strict cross-field validators so P02, P03, and P06 can execute in parallel without interface drift.

**Tech Stack:** Python 3.12, Pydantic v2, Pydantic Settings, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：无（以 Phase 1 / 1.1 / 1.2 已完成基线为前置）
- **并行性**：不可并行；Wave 1 独占入口，P02 / P03 / P06 等待本 Plan 交接后启动。
- **独占路径**：
  - `docs/specs/phase1/SPEC.md`
  - `docs/contracts/phase1/**`
  - `backend/config.example.yaml`
  - `backend/app/common/config.py`
  - `backend/app/agent/__init__.py`
  - `backend/app/agent/models.py`
  - `backend/app/agent/contracts.py`
  - `backend/app/schemas/**`
  - `backend/tests/agent/test_contracts.py`、`backend/tests/agent/fixtures/**`、`backend/tests/fakes/**`、`backend/tests/unit/api/test_contracts.py`、`backend/tests/unit/common/test_config.py`
- **禁止项**：不新增 DB 模型或 Alembic 迁移（归属 P02）；不新增 Loop 级墙钟总超时配置；不修改前端代码（归属 P06）；不得使用 `Any` 或裸 `# type: ignore`。

## Global Constraints

- `extra="forbid"` and `frozen=True` on all API, Agent domain, and Settings models (`AGENTS.md` §3).
- No physical foreign keys in DB design (`AGENTS.md` §3, `SPEC.md` §2.2).
- Redis Stream key format is `conversation:{conversation_id}:turn:{turn_id}:events`; no cross-turn `clear()` (`SPEC.md` §3 F1).
- `TurnStatus` values are strictly `"running"`, `"completed"`, `"failed"` (`SPEC.md` §2.2).
- `TurnUsage` token counts (`input_tokens`, `output_tokens`, `total_tokens`) are non-negative integers (`ge=0`); absent usage is `None`, never fabricated `0` (`SPEC.md` §2.3).
- `llm.stream_usage` is `bool | None = None`; `openai`/`deepseek`/`qwen` default `supports_stream_usage=True`, `custom` defaults `False` (`SPEC.md` §2.3).
- No loop-level wall-clock timeout setting (`SPEC.md` §3 F6).
- `invalid_tool_calls` follows Option A: valid `id` + `name` convert to persisted tool call + `tool_invalid_arguments` `ToolMessage`; missing `id` or `name` fails with `agent_invalid_tool_call` (`SPEC.md` §3 F3).
- All public entity IDs (`turn_id`, `parent_turn_id`, `request_message_id`, `final_message_id`) are positive decimal strings matching `^[1-9][0-9]*$`.

## Review Focus

- `TurnUsage` rejecting negative token counts (`input_tokens=-1`) or `total_tokens < 0` with `ValidationError`.
- `PersistedMessage` rejecting `user` messages with non-null `turn_id` and rejecting `assistant`/`tool` messages with `turn_id=None`.
- `MessagePersistedData` rejecting non-null `usage` when `message_kind == "tool"` while accepting `TurnUsageResponse | None` when `message_kind == "assistant"`.
- `LLMSettings` accepting `stream_usage` omitted (`None`), `True`, and `False`, while rejecting unknown keys like `max_loop_duration_seconds` under `agent.loop`.
- `AgentEventEnvelope` rejecting missing or non-numeric `turn_id` (e.g., `"0"`, `""`, `"abc"`).

---

### Task 1: Revise Phase 1 SPEC & Freeze Contracts / Golden Fixtures

**Files:**
- Modify: `docs/specs/phase1/SPEC.md:20-35,100-115,530-580,765-895,920-975`
- Modify: `docs/contracts/phase1/decisions.md:1-42`
- Modify: `docs/contracts/phase1/http-golden.json:1-82`
- Modify: `docs/contracts/phase1/sse-golden.json:1-107`
- Modify: `docs/contracts/phase1/agent-trace-golden.json`
- Test: `backend/tests/agent/test_contracts.py`

**Interfaces:**
- Consumes: `docs/specs/fix-phase1/SPEC.md` v1.0
- Produces: Frozen JSON golden fixtures for `message_accepted` (with `turn`), `turn_list` (`GET /api/v1/conversations/{id}/turns`), `assistant_persisted` (with `turn_id` & `usage`), `tool_persisted` (with `turn_id`), `loop_completed` (with `usage`), `loop_failed` (with optional `usage`), `stream_reset` (with `turn_id`).

- [ ] **Step 1: Write the failing golden-fixture contract test**

Add assertions in `backend/tests/agent/test_contracts.py` checking:
```python
def test_fix_phase1_golden_fixtures_define_turn_and_usage() -> None:
    http_golden = _load_json("http-golden.json")
    sse_golden = _load_json("sse-golden.json")
    assert "turn" in http_golden["message_accepted"]
    assert "turn_list" in http_golden
    assert http_golden["turn_list"]["total_usage"] == {
        "input_tokens": 120,
        "output_tokens": 45,
        "total_tokens": 165,
    }
    assert sse_golden["assistant_persisted"]["turn_id"] == "789"
    assert sse_golden["assistant_persisted"]["data"]["usage"] == {
        "input_tokens": 120,
        "output_tokens": 45,
        "total_tokens": 165,
    }
    assert sse_golden["tool_persisted"]["turn_id"] == "789"
    assert sse_golden["tool_persisted"]["data"]["usage"] is None
    assert sse_golden["stream_reset"]["turn_id"] == "789"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/agent/test_contracts.py::test_fix_phase1_golden_fixtures_define_turn_and_usage -v`
Expected: FAIL (`KeyError: 'turn'` / `'turn_list'` / `'turn_id'`).

- [ ] **Step 3: Update `docs/specs/phase1/SPEC.md` and `docs/contracts/phase1/*`**

Amend `docs/specs/phase1/SPEC.md` and `docs/contracts/phase1/decisions.md` with dated controlled amendments for:
1. `Turn` domain entity, zero physical FKs across all tables, `uq_messages_turn_tool_call`, active-path `load_context`.
2. Redis key `conversation:{conversation_id}:turn:{turn_id}:events`, removal of cross-turn `clear()`, `RUNNING + 0-0` cold-start wait, frontend `STREAM_RESET` conversation refresh.
3. F2 terminal commit sequence: write `agent.loop.completed` + `[DONE]` to Redis → release `TaskRegistry` active slot (keep strong ref in draining set) → commit `complete_turn` (`Turn=completed` + `Conversation=idle`).
4. F3 Option A (`invalid_tool_calls` with valid `id`+`name` -> `tool_invalid_arguments` `ToolMessage`; missing `id`/`name` -> `agent_invalid_tool_call`).
5. `supports_stream_usage` Profile defaults + `llm.stream_usage` override + `GET /api/v1/conversations/{conversation_id}/turns`.

Update `http-golden.json`, `sse-golden.json`, and `agent-trace-golden.json` to include `turn_id`, `turn`, `turn_list`, and `usage`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest backend/tests/agent/test_contracts.py::test_fix_phase1_golden_fixtures_define_turn_and_usage -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add docs/specs/phase1/SPEC.md docs/contracts/phase1 backend/tests/agent/test_contracts.py
git commit -m "docs(contracts): freeze fix-phase1 turn, usage, and loop amendments"
```

---

### Task 2: Add `llm.stream_usage` Setting & Reject Removed Timeout Keys

**Files:**
- Modify: `backend/app/common/config.py` (`LLMSettings`)
- Modify: `backend/config.example.yaml:57-75`
- Test: `backend/tests/unit/common/test_config.py`

**Interfaces:**
- Consumes: `backend/app/common/config.py` (`_SettingsGroup`, `LLMSettings`)
- Produces: `LLMSettings.stream_usage: bool | None = None`

- [ ] **Step 1: Write the failing config tests**

Add to `backend/tests/unit/common/test_config.py`:
```python
def test_llm_stream_usage_defaults_to_none_and_accepts_explicit_booleans(tmp_path: Path) -> None:
    default_settings = _load_example_settings(tmp_path)
    assert default_settings.llm.stream_usage is None
    assert _load_example_settings(tmp_path, llm_overrides={"stream_usage": True}).llm.stream_usage is True
    assert _load_example_settings(tmp_path, llm_overrides={"stream_usage": False}).llm.stream_usage is False

def test_agent_loop_settings_reject_unknown_timeout_key(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        _load_example_settings(tmp_path, agent_loop_overrides={"max_loop_duration_seconds": 300})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/unit/common/test_config.py -k "stream_usage or unknown_timeout" -v`
Expected: FAIL (`AttributeError` / `ValidationError` on `stream_usage`).

- [ ] **Step 3: Add `stream_usage: bool | None = None` to `LLMSettings` in `backend/app/common/config.py` and document in `backend/config.example.yaml`**

Add field `stream_usage: bool | None = None` on `LLMSettings`; add commented/null default `stream_usage: null` under `llm:` in `backend/config.example.yaml`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest backend/tests/unit/common/test_config.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/common/config.py backend/config.example.yaml backend/tests/unit/common/test_config.py
git commit -m "feat(config): add optional llm.stream_usage override"
```

---

### Task 3: Extend Agent Domain Models & Runtime Port Contracts

**Files:**
- Modify: `backend/app/agent/models.py:24-203`
- Modify: `backend/app/agent/contracts.py:36-117`
- Modify: `backend/app/agent/__init__.py`
- Modify: `backend/tests/fakes/llm.py`
- Modify: `backend/tests/agent/fixtures/contract_trace.py`
- Test: `backend/tests/agent/test_contracts.py`

**Interfaces:**
- Consumes: `backend/app/schemas/turn.py` (created in Task 4 — keep `agent/models.py` independent of `schemas/turn.py` by defining domain `TurnStatus` & `TurnUsage` in `agent/models.py` and re-exporting/mapping in `schemas/turn.py`)
- Produces:
  - `TurnStatus(StrEnum)` (`RUNNING = "running"`, `COMPLETED = "completed"`, `FAILED = "failed"`)
  - `TurnUsage(FrozenModel)` (`input_tokens: int`, `output_tokens: int`, `total_tokens: int`, `def add(self, other: TurnUsage | None) -> TurnUsage`)
  - `AgentExecutionContext(user_id: int, conversation_id: int, request_message_id: int, turn_id: int)`
  - `ConversationStreamState(user_id: int, conversation_id: int, request_message_id: int | None, turn_id: int | None, agent_status: AgentStatus)`
  - `PersistedMessage(..., turn_id: int | None = None)` with role shape validation
  - `ProviderConfig(..., stream_usage: bool = False)`
  - `InternalMessagePersisted(..., usage: TurnUsage | None = None)`
  - `BaseAgentEventSinkFactory(ABC)` with `def for_context(self, context: AgentExecutionContext) -> BaseAgentEventSink`
  - `BaseMessagePersistence` methods:
    - `async def load_context(self, context: AgentExecutionContext) -> Sequence[PersistedMessage]`
    - `async def persist_assistant(self, context: AgentExecutionContext, message: AIMessage, completion_id: str, *, first_token_at: datetime | None = None, step_usage: TurnUsage | None = None) -> tuple[PersistedMessage, TurnUsage | None]`
    - `async def persist_tool_result(self, invocation: ToolInvocation, result: ToolExecutionResult) -> PersistedMessage`
    - `async def complete_turn(self, context: AgentExecutionContext, *, final_message_id: int, first_token_at: datetime | None = None) -> TurnUsage | None`
    - `async def fail_and_repair(self, context: AgentExecutionContext, code: str, message: str, *, first_token_at: datetime | None = None) -> TurnUsage | None`

- [ ] **Step 1: Write the failing domain model validation tests**

Add to `backend/tests/agent/test_contracts.py`:
```python
def test_turn_usage_rejects_negative_counts_and_sums_cleanly() -> None:
    with pytest.raises(ValidationError):
        TurnUsage(input_tokens=-1, output_tokens=0, total_tokens=0)
    first = TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    second = TurnUsage(input_tokens=20, output_tokens=7, total_tokens=27)
    assert first.add(second) == TurnUsage(input_tokens=30, output_tokens=12, total_tokens=42)
    assert first.add(None) == first

def test_persisted_message_enforces_turn_id_by_role() -> None:
    with pytest.raises(ValidationError):
        PersistedMessage(
            id=1, user_id=1, conversation_id=1, sequence_no=1,
            role=MessageRole.USER, content="hi", turn_id=9,
        )
    with pytest.raises(ValidationError):
        PersistedMessage(
            id=2, user_id=1, conversation_id=1, sequence_no=2,
            role=MessageRole.ASSISTANT, content="ok", request_message_id=1, turn_id=None,
        )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/agent/test_contracts.py -k "turn_usage or turn_id_by_role" -v`
Expected: FAIL (`ImportError` / `ValidationError` not raised).

- [ ] **Step 3: Implement domain models and port updates in `backend/app/agent/models.py`, `contracts.py`, and `__init__.py`**

Update `PersistedMessage.validate_role_shape` so `USER` forbids `turn_id`, while `ASSISTANT` and `TOOL` require `turn_id is not None`. Export `TurnStatus`, `TurnUsage`, and `BaseAgentEventSinkFactory` from `backend/app/agent/__init__.py`. Update `backend/tests/fakes/llm.py` to support scripted `usage_metadata` and `invalid_tool_calls` for P04/P05 tests.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest backend/tests/agent/test_contracts.py -k "turn_usage or turn_id_by_role" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/agent/models.py backend/app/agent/contracts.py backend/app/agent/__init__.py backend/tests/fakes/llm.py backend/tests/agent/fixtures/ backend/tests/agent/test_contracts.py
git commit -m "feat(agent): add TurnStatus, TurnUsage, turn_id context, and sink factory port"
```

---

### Task 4: Add Public Turn, Message, SSE & Provider Schemas

**Files:**
- Create: `backend/app/schemas/turn.py`
- Modify: `backend/app/schemas/__init__.py`
- Modify: `backend/app/schemas/message.py:27-64`
- Modify: `backend/app/schemas/sse.py:60-201`
- Modify: `backend/app/schemas/provider.py:7-18`
- Test: `backend/tests/unit/api/test_contracts.py`

**Interfaces:**
- Consumes: `TurnStatus`, `TurnUsage` from `backend.app.agent`; `TurnRecord` (string-typed `from_record` or protocol/TYPE_CHECKING until P02 defines `TurnRecord` — prefer defining `TurnUsageResponse`, `TurnError`, `TurnResponse`, `TurnListResponse` in `schemas/turn.py` with `from_record` added cleanly or taking a structural record; even cleaner: P02 adds `TurnRecord` and `TurnResponse.from_record` or P01 keeps `TurnResponse` pure Pydantic and P02/P05 constructs it via `from_record` — let P01 define `TurnResponse` pure Pydantic fields without importing `TurnRecord`, and P05 constructs `TurnResponse` from `TurnRecord` in `api/v1/` or via a mapper! Zero circular P01→P02 dependency!).
- Produces:
  - `TurnUsageResponse(ApiModel)`: `input_tokens: int`, `output_tokens: int`, `total_tokens: int` (`ge=0`)
  - `TurnError(ApiModel)`: `code: str`, `message: str`
  - `TurnResponse(ApiModel)`: `id: EntityId`, `conversation_id: EntityId`, `turn_no: SequenceNumber`, `parent_turn_id: EntityId | None`, `request_message_id: EntityId`, `attempt_no: int`, `is_active: bool`, `turn_status: TurnStatus`, `final_message_id: EntityId | None`, `provider: str`, `model: str`, `model_calls: int`, `tool_calls: int`, `usage: TurnUsageResponse | None`, `error: TurnError | None`, `started_at: UtcDatetime`, `first_token_at: UtcDatetime | None`, `finished_at: UtcDatetime | None`
  - `TurnListResponse(ApiModel)`: `items: tuple[TurnResponse, ...]`, `total_usage: TurnUsageResponse | None`
  - `MessageResponse`: adds `turn_id: EntityId | None`
  - `MessageSubmissionResponse`: adds `turn: TurnResponse`
  - `PublicMessage`: adds `turn_id: EntityId`
  - `AgentEventEnvelope`: adds `turn_id: EntityId` (pattern `^[1-9][0-9]*$`)
  - `MessagePersistedData`: adds `usage: TurnUsageResponse | None = None` (validator rejects non-null `usage` when `message_kind == "tool"`)
  - `LoopCompletedData`: adds `usage: TurnUsageResponse | None = None`
  - `LoopFailedData`: adds `usage: TurnUsageResponse | None = None`
  - `ProviderProfileCapabilities`: adds `supports_stream_usage: bool`

- [ ] **Step 1: Write the failing schema contract tests**

Add to `backend/tests/unit/api/test_contracts.py`:
```python
def test_sse_envelope_requires_positive_turn_id_and_forbids_tool_usage() -> None:
    sse_golden = _load_json("sse-golden.json")
    envelope = AgentEventEnvelope.model_validate(sse_golden["assistant_persisted"])
    assert envelope.turn_id == "789"
    assert isinstance(envelope.data, MessagePersistedData)
    assert envelope.data.usage == TurnUsageResponse(
        input_tokens=120, output_tokens=45, total_tokens=165
    )

    bad_turn = {**sse_golden["stream_reset"], "turn_id": "0"}
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(bad_turn)

    bad_tool = deepcopy(sse_golden["tool_persisted"])
    bad_tool["data"]["usage"] = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(bad_tool)

def test_http_turn_list_and_message_accepted_match_golden() -> None:
    http_golden = _load_json("http-golden.json")
    turns = TurnListResponse.model_validate(http_golden["turn_list"])
    assert len(turns.items) == 1
    assert turns.total_usage is not None
    submission = MessageSubmissionResponse.model_validate(http_golden["message_accepted"])
    assert submission.turn.request_message_id == submission.user_message.id
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/unit/api/test_contracts.py -k "turn_id or turn_list" -v`
Expected: FAIL (`ImportError: cannot import name 'TurnListResponse'`).

- [ ] **Step 3: Implement `backend/app/schemas/turn.py` and update `message.py`, `sse.py`, `provider.py`, `__init__.py`**

Keep `schemas/turn.py` free of `backend.app.db` imports so P01 stays decoupled from P02. Update `MessageResponse.from_record` to read `turn_id` only after P02 adds `MessageRecord.turn_id` (or read `getattr`? No — never use `getattr` to hide missing fields; add `turn_id: EntityId | None = None` default on `MessageResponse` only if needed, or even better: in P01 keep `MessageResponse.turn_id: EntityId | None` required on schema and pass `turn_id=None` placeholder in `from_record`? No, P02 owns `MessageRecord.turn_id`, so P01 updates `MessageResponse` and P05/P02 syncs `from_record` — actually `schemas/message.py` is owned by P01, so let's keep `MessageResponse.from_record` accepting `record: MessageRecord` cleanly by having P01 leave `from_record` reading `record.turn_id` only once `MessageRecord` has it, OR P01 includes the 1-line `turn_id: int | None = Field(default=None, gt=0)` on `MessageRecord`? No, P02 owns `entities.py`. Cleanest: remove `from_record` DB coupling or have `MessageResponse.from_record(record: MessageRecord, *, turn_id: int | None = None)` until P02/P05 wires `record.turn_id`!). Use explicit typed parameter `turn_id: int | None = None` on `MessageResponse.from_record` so P01 compiles under `mypy strict` immediately without touching `backend/app/db/entities.py`!

- [ ] **Step 4: Run targeted tests and lint**

Run:
```bash
uv run pytest backend/tests/agent/test_contracts.py backend/tests/unit/api/test_contracts.py backend/tests/unit/common/test_config.py -q
uv run ruff check backend/app/common/config.py backend/app/agent/models.py backend/app/agent/contracts.py backend/app/schemas backend/tests/agent/test_contracts.py backend/tests/unit/api/test_contracts.py backend/tests/unit/common/test_config.py
```
Expected: All targeted contract & config tests PASS, Ruff 0 errors.

- [ ] **Step 5: Commit & Record Handoff**

```bash
git add backend/app/schemas backend/tests/unit/api/test_contracts.py
git commit -m "feat(schemas): add Turn, TurnUsage, and turn_id HTTP/SSE schemas"
```

Record final frozen signatures and golden fixture keys in the handoff section below so P02, P03, and P06 can begin in parallel.

## 验收与交接

- 待 P01 完成后回填：实际验证命令与结果、冻结的 HTTP/SSE schema 字段清单、`BaseMessagePersistence` 与 `BaseAgentEventSinkFactory` 最终签名。
