# fix-phase1 / Plan 02: PostgreSQL `turns` Table, Zero Physical FKs & Repositories Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the `turns` table and `messages.turn_id` column, drop all 4 legacy physical foreign keys across the database, switch `tool_call_id` uniqueness to per-turn scope, backfill historical rows cleanly, and implement `TurnRepository` plus active-path windowed context queries in `MessageRepository`.

**Architecture:** Enforce zero physical foreign keys (`pg_constraint.contype = 'f'` count == 0) in both Alembic migrations and SQLAlchemy ORM models, relying on `User -> Conversation` `SELECT ... FOR UPDATE` row locks, partial unique indexes (`uq_turns_conversation_running`, `uq_turns_active_request_message`), and Repository validation for integrity. Keep all ORM objects encapsulated inside `backend/app/db/` and return immutable Pydantic `*Record` values.

**Tech Stack:** Python 3.12, SQLAlchemy async, asyncpg, Alembic, PostgreSQL 16+, Pydantic v2, pytest.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0, §2 & §3 F5)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P01（契约冻结与公共模型）完成并交接。
- **并行性**：Wave 2，可与 P03、P06 并行执行。
- **独占路径**：
  - `backend/app/db/__init__.py`
  - `backend/app/db/entities.py`
  - `backend/app/db/models/**`
  - `backend/app/db/repositories/**`
  - `backend/app/db/migrations/versions/*_fix_phase1_turns.py`
  - `backend/tests/unit/db/**`
  - `backend/tests/integration/db/**`
- **禁止项**：禁止保留或新增任何物理外键；禁止用 SQLite 或 mock 代替真实 PostgreSQL 验证迁移、CHECK 约束和部分唯一索引；禁止修改 `backend/app/agent/**`、`services/**`、`api/**` 或 `frontend/**`。

## Global Constraints

- Zero physical foreign keys (`FOREIGN KEY` / `ForeignKeyConstraint`) in any table, ORM model, or migration (`AGENTS.md` §3).
- `turns` columns: `id`, `user_id`, `conversation_id`, `turn_no`, `parent_turn_id`, `request_message_id`, `attempt_no` (default 1), `is_active` (default `TRUE`), `final_message_id`, `turn_status` (`ENUM('running','completed','failed')`), `provider`, `model`, `started_at`, `first_token_at`, `finished_at`, `model_calls`, `tool_calls`, `input_tokens`, `output_tokens`, `total_tokens`, `error_code`, `error_message`, plus `AuditMixin` (`status`, `created_at`, `updated_at`).
- `turns` indexes/constraints: `uq_turns_conversation_turn_no`, `uq_turns_conversation_request_attempt`, `uq_turns_active_request_message` (`WHERE status='normal' AND is_active=TRUE`), `uq_turns_conversation_running` (`WHERE status='normal' AND turn_status='running'`), `ix_turns_user_conversation_status_turn_no_desc`, `ix_turns_user_conversation_active_parent`, `ix_turns_analytics_created_status_model`, `ck_turns_terminal_shape`.
- `messages`: add `turn_id BIGINT NULL`, index `(user_id, conversation_id, turn_id, sequence_no)`, replace `uq_messages_conversation_tool_call` with `uq_messages_turn_tool_call` (`UNIQUE (turn_id, tool_call_id) WHERE role='tool' AND tool_call_id IS NOT NULL`), enforce `user => turn_id IS NULL` and `assistant/tool => turn_id IS NOT NULL`.
- Drop legacy FKs: `fk_conversations_user_id_users`, `fk_messages_user_id_users`, `fk_messages_conversation_id_conversations`, `fk_messages_request_message_id_messages`.
- Soft-deleting a conversation must soft-delete both its `messages` and its `turns` in the same transaction.

## Review Focus

- Historical migration backfill when a conversation has multiple `user` messages including one failed/interrupted turn with zero assistant messages (must still create a valid `turns` row passing `ck_turns_terminal_shape` and chain `parent_turn_id` cleanly).
- Two distinct Turns in the same conversation reusing the exact same `tool_call_id` (must succeed under `uq_messages_turn_tool_call`, while duplicate `tool_call_id` inside one Turn must raise `IntegrityError`).
- `list_active_context_window` when the tail window lands inside an assistant+tool group (must expand backward to include the owning assistant message so `build_context` never sees a dangling tool message).
- `list_active_context_window` filtering out messages belonging to an inactive Turn (`is_active = FALSE`) AND messages with `sequence_no > max_sequence_no`.
- `record_model_step` accumulating `input_tokens / output_tokens / total_tokens` cleanly when the first call returns `None` usage and a later call returns non-null usage (and preserving `first_token_at` once set without overwriting).

---

### Task 1: Create Alembic Migration for `turns`, Backfill & Dropping All Physical FKs

**Files:**
- Create: `backend/app/db/migrations/versions/20261205_0003_fix_phase1_turns.py` (revises `20260809_0002_phase15_auth`)
- Test: `backend/tests/integration/db/test_migrations.py`

**Interfaces:**
- Consumes: Alembic revision `20260809_0002_phase15_auth`
- Produces: Alembic head `20261205_0003_fix_phase1_turns`

- [ ] **Step 1: Write the failing real-PostgreSQL migration & backfill test**

Add to `backend/tests/integration/db/test_migrations.py`:
```python
async def test_fix_phase1_migration_drops_all_fks_and_backfills_turns(alembic_db: AsyncEngine) -> None:
    # Upgrade to 20260809_0002_phase15_auth, seed user + conversation with 2 user turns
    # (turn 1: user + assistant tool_call + tool + assistant final; turn 2: user only, failed)
    # Then upgrade to head.
    async with alembic_db.connect() as conn:
        fk_count = await conn.scalar(
            text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")
        )
        assert fk_count == 0
        turns = (await conn.execute(
            text("SELECT turn_no, parent_turn_id, attempt_no, is_active, turn_status, final_message_id FROM turns ORDER BY turn_no")
        )).mappings().all()
        assert len(turns) == 2
        assert turns[0]["parent_turn_id"] is None
        assert turns[1]["parent_turn_id"] is not None
        assert turns[0]["turn_status"] == "completed"
        assert turns[1]["turn_status"] == "failed"
        null_turn_msgs = await conn.scalar(
            text("SELECT count(*) FROM messages WHERE role IN ('assistant', 'tool') AND turn_id IS NULL")
        )
        assert null_turn_msgs == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/integration/db/test_migrations.py::test_fix_phase1_migration_drops_all_fks_and_backfills_turns -v`
Expected: FAIL (`fk_count == 4`, `turns` table does not exist).

- [ ] **Step 3: Implement `20261205_0003_fix_phase1_turns.py`**

In `upgrade()`:
1. Create `turn_status` enum and `turns` table with all columns, CHECK `ck_turns_terminal_shape`, and indexes (zero FKs).
2. Add nullable `messages.turn_id` and index `ix_messages_user_conversation_turn_sequence`.
3. Run deterministic SQL backfill:
   - Insert one `turns` row per existing `messages` row with `role = 'user'` ordered by `(conversation_id, sequence_no)`, deriving `turn_no = row_number()`, `attempt_no = 1`, `is_active = TRUE`, `provider = 'unknown'`, `model = 'unknown'`, `model_calls`, `tool_calls`, `final_message_id`, `turn_status` (using conversation status for the latest turn, `'completed'` if a final non-tool assistant exists else `'failed'` with `'migrated_incomplete'`), `started_at`, `finished_at`.
   - Update `turns.parent_turn_id` to the previous `turn_no - 1` row in the same `conversation_id`.
   - Backfill `messages.turn_id` for all `assistant` and `tool` rows by matching `(conversation_id, request_message_id)`.
4. Replace `message_role_shape` CHECK constraint to require `turn_id IS NULL` for `user` and `turn_id IS NOT NULL` for `assistant`/`tool`.
5. Drop `uq_messages_conversation_tool_call` and create `uq_messages_turn_tool_call`.
6. Drop the 4 legacy FK constraints (`fk_conversations_user_id_users`, `fk_messages_user_id_users`, `fk_messages_conversation_id_conversations`, `fk_messages_request_message_id_messages`).

Implement full reversible `downgrade()`.

- [ ] **Step 4: Run migration tests to verify pass (including upgrade -> downgrade -> upgrade)**

Run: `uv run pytest backend/tests/integration/db/test_migrations.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/db/migrations/versions/20261205_0003_fix_phase1_turns.py backend/tests/integration/db/test_migrations.py
git commit -m "feat(db): add turns table, backfill history, and drop all physical foreign keys"
```

---

### Task 2: Sync ORM Models (`Turn`, `Conversation`, `Message`, `User`) & Entities

**Files:**
- Create: `backend/app/db/models/turn.py`
- Modify: `backend/app/db/models/__init__.py`
- Modify: `backend/app/db/models/conversation.py:10-75`
- Modify: `backend/app/db/models/message.py:11-181`
- Modify: `backend/app/db/models/user.py`
- Modify: `backend/app/db/entities.py:48-112`
- Modify: `backend/app/db/repositories/mappers.py`
- Test: `backend/tests/unit/db/test_models.py`

**Interfaces:**
- Consumes: `TurnStatus`, `TurnUsage` from `backend.app.agent`
- Produces:
  - ORM `Turn(AuditMixin, Base)` (`__tablename__ = "turns"`)
  - `TurnRecord(DatabaseModel)` (all `turns` columns + `@property def usage(self) -> TurnUsage | None`)
  - `CreateTurn(DatabaseModel)`: `turn_no: int`, `parent_turn_id: int | None`, `request_message_id: int`, `attempt_no: int = 1`, `is_active: bool = True`, `provider: str`, `model: str`
  - `MessageRecord.turn_id: int | None = Field(default=None, gt=0)`
  - `CreateAssistantMessage.turn_id: int = Field(gt=0)`
  - `CreateToolMessage.turn_id: int = Field(gt=0)`
  - `UnmatchedToolCall.turn_id: int = Field(gt=0)`
  - `to_turn_record(model: Turn) -> TurnRecord`

- [ ] **Step 1: Write the failing ORM metadata & entity tests**

Add to `backend/tests/unit/db/test_models.py`:
```python
def test_sqlalchemy_metadata_contains_zero_foreign_keys() -> None:
    foreign_keys = [fk for table in Base.metadata.tables.values() for fk in table.foreign_keys]
    assert foreign_keys == []
    assert "turns" in Base.metadata.tables
    assert "turn_id" in Base.metadata.tables["messages"].c

def test_turn_record_usage_property_returns_none_only_when_all_null() -> None:
    record = _make_turn_record(input_tokens=None, output_tokens=None, total_tokens=None)
    assert record.usage is None
    with_usage = _make_turn_record(input_tokens=10, output_tokens=5, total_tokens=15)
    assert with_usage.usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest backend/tests/unit/db/test_models.py -v`
Expected: FAIL (`foreign_keys` non-empty, `Turn` not found).

- [ ] **Step 3: Implement `Turn` ORM, remove `ForeignKey(...)` and unused `relationship(...)` across ORM models, and update `entities.py` / `mappers.py`**

Remove all `ForeignKey(...)` from `Conversation` and `Message`, clean up `relationship(...)` declarations that relied on physical FK metadata (or specify `primaryjoin` + `foreign()` if still referenced — check with `rg` first; all existing relationships are `lazy="raise"` and unused in repositories). Update `Message` constraints/indexes to match the migration.

- [ ] **Step 4: Run unit DB tests**

Run: `uv run pytest backend/tests/unit/db/test_models.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/db/models backend/app/db/entities.py backend/app/db/repositories/mappers.py backend/tests/unit/db/test_models.py
git commit -m "feat(db): add Turn ORM/entities and remove physical foreign keys from ORM"
```

---

### Task 3: Implement `TurnRepository` and Update `MessageRepository` / `ConversationRepository`

**Files:**
- Create: `backend/app/db/repositories/turns.py`
- Modify: `backend/app/db/repositories/messages.py:22-244`
- Modify: `backend/app/db/repositories/conversations.py:176-205`
- Modify: `backend/app/db/repositories/__init__.py`
- Modify: `backend/app/db/__init__.py`
- Test: `backend/tests/integration/db/test_repositories.py`
- Test: `backend/tests/integration/db/test_concurrency.py`

**Interfaces:**
- Consumes: `Turn`, `Message`, `Conversation`, `TurnRecord`, `CreateTurn`, `TurnUsage`, `TurnStatus`
- Produces:
  - `TurnRepository(session: AsyncSession)`:
    - `async def next_turn_no_while_conversation_locked(self, user_id: int, conversation_id: int) -> int`
    - `async def create_running(self, user_id: int, conversation_id: int, command: CreateTurn) -> TurnRecord`
    - `async def get_normal_for_user(self, user_id: int, conversation_id: int, turn_id: int) -> TurnRecord | None`
    - `async def get_latest_active_for_conversation(self, user_id: int, conversation_id: int) -> TurnRecord | None`
    - `async def get_active_by_request_message_id(self, user_id: int, conversation_id: int, request_message_id: int) -> TurnRecord | None`
    - `async def list_active_for_conversation(self, user_id: int, conversation_id: int) -> tuple[TurnRecord, ...]`
    - `async def list_running_for_recovery(self, user_id: int) -> tuple[TurnRecord, ...]`
    - `async def list_all_running_for_recovery(self) -> tuple[TurnRecord, ...]`
    - `async def record_model_step(self, user_id: int, conversation_id: int, turn_id: int, *, first_token_at: datetime | None, step_usage: TurnUsage | None) -> TurnRecord | None`
    - `async def increment_tool_calls(self, user_id: int, conversation_id: int, turn_id: int, *, delta: int = 1) -> TurnRecord | None`
    - `async def mark_completed(self, user_id: int, conversation_id: int, turn_id: int, *, final_message_id: int, first_token_at: datetime | None) -> TurnRecord | None`
    - `async def mark_failed(self, user_id: int, conversation_id: int, turn_id: int, *, error_code: str, error_message: str, first_token_at: datetime | None) -> TurnRecord | None`
  - `MessageRepository`:
    - `async def get_latest_user_message_id(self, user_id: int, conversation_id: int) -> int | None`
    - `async def list_active_context_window(self, user_id: int, conversation_id: int, *, max_sequence_no: int, message_limit: int) -> tuple[MessageRecord, ...]`
    - `find_unmatched_tool_calls(..., turn_id: int | None = None)`

- [ ] **Step 1: Write the failing real-PostgreSQL repository & concurrency tests**

Add tests to `backend/tests/integration/db/test_repositories.py` and `test_concurrency.py` covering all 5 Review Focus items:
1. `test_turn_repository_preserves_failed_history_accumulates_usage_and_keeps_first_token_at`: Turn 1 fails (`error_code="agent_execution_failed"`), Turn 2 succeeds across 2 model steps (step 1 `usage=None`, step 2 `usage=(10,5,15)`), verify Turn 1 row untouched, Turn 2 `first_token_at` preserved, `usage=(10,5,15)`, `model_calls=2`.
2. `test_turn_partial_unique_indexes_and_per_turn_tool_call_uniqueness`: two running Turns in one conversation fail with `IntegrityError`; two active Turns for one `request_message_id` fail with `IntegrityError`; two distinct Turns with same `tool_call_id="call_1"` succeed while same Turn duplicate fails.
3. `test_list_active_context_window_excludes_inactive_turns_future_seqs_and_expands_tool_group`: seed inactive Turn (`is_active=FALSE`), active Turn with assistant+2 tool messages at window boundary, and a later message `sequence_no > max_sequence_no`; assert returned tuple excludes inactive & future messages and includes the complete boundary assistant+tool group in ascending `sequence_no` order.
4. `test_soft_delete_conversation_marks_turns_and_messages_deleted`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/integration/db/test_repositories.py backend/tests/integration/db/test_concurrency.py -k "turn or active_context_window" -v`
Expected: FAIL (`ImportError: TurnRepository`).

- [ ] **Step 3: Implement `TurnRepository` and update `MessageRepository` & `ConversationRepository`**

- In `TurnRepository.record_model_step`: update `first_token_at = COALESCE(first_token_at, :first_token_at)`, increment `model_calls = model_calls + 1`, and if `step_usage is not None`, update `input_tokens = COALESCE(input_tokens, 0) + :in`, `output_tokens = COALESCE(output_tokens, 0) + :out`, `total_tokens = COALESCE(total_tokens, 0) + :total`.
- In `MessageRepository.list_active_context_window`:
  - Query `messages` where `user_id`, `conversation_id`, `status='normal'`, `sequence_no <= max_sequence_no`, and `(role = 'user' OR EXISTS (SELECT 1 FROM turns t WHERE t.id = messages.turn_id AND t.status = 'normal' AND t.is_active = TRUE))` ordered by `sequence_no DESC` with `LIMIT message_limit`.
  - Reverse to ascending order; if the earliest fetched row is `role == 'tool'`, fetch backward (`sequence_no < earliest.sequence_no`) until the owning `assistant` message (same `turn_id`, `role == 'assistant'`) is included so no tool group is split mid-group.
- In `ConversationRepository.soft_delete_with_messages`: also `UPDATE turns SET status='deleted', updated_at=changed_at WHERE user_id=... AND conversation_id=... AND status='normal'`.

- [ ] **Step 4: Run targeted DB tests, Ruff & mypy**

Run:
```bash
uv run pytest backend/tests/unit/db backend/tests/integration/db -q
uv run ruff check backend/app/db backend/tests/unit/db backend/tests/integration/db
uv run mypy backend/app/db
```
Expected: All PASS, 0 lint/type errors.

- [ ] **Step 5: Commit & Record Handoff**

```bash
git add backend/app/db backend/tests/unit/db backend/tests/integration/db
git commit -m "feat(db): implement TurnRepository, active context window, and soft-delete sync"
```

## 验收与交接

- 待 P02 完成后回填：实际迁移版本号、`pg_constraint` 零物理外键验证输出、`TurnRepository` / `MessageRepository` 最终导出符号。
