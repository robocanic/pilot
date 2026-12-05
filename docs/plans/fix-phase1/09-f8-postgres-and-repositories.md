# fix-phase1 / Plan 09: F8 PostgreSQL Indexes & Repository Extensions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Add the reversible Alembic migration for user-scoped `client_message_id` idempotency and active-turn reverse pagination indexing (with zero physical foreign keys), and extend `ConversationRepository`, `TurnRepository`, and `MessageRepository` to support single-transaction Turn-First reads, unified conversation+first-turn creation, and turn-scoped stream state lookup.

**Architecture:** Keep `conversations` table schema unchanged (per SPEC §8.2). Add one minimal reversible migration (`uq_messages_user_client_message` replacing `uq_messages_user_conversation_client_message`, plus `ix_turns_active_conversation_turn_no_desc`), mirror the indexes in SQLAlchemy ORM models, and implement typed Repository methods returning immutable Pydantic entities without any N+1 queries or physical FKs.

**Tech Stack:** Python 3.12, SQLAlchemy 2.x async, asyncpg, Alembic, PostgreSQL 16, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v2.0 §8.3–§8.5)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P08 已完成
- **并行性**：Wave 7，可与 P11（前端）并行，独占 `backend/app/db/**` 与 DB 迁移/测试。
- **独占路径**：
  - `backend/app/db/migrations/versions/20261205_0004_fix_phase1_f8_indexes.py`
  - `backend/app/db/models/message.py`、`backend/app/db/models/turn.py`
  - `backend/app/db/entities.py`
  - `backend/app/db/repositories/conversations.py`、`backend/app/db/repositories/turns.py`、`backend/app/db/repositories/messages.py`
  - `backend/app/db/__init__.py`
  - `backend/tests/unit/db/test_models.py`、`backend/tests/integration/db/**`
- **禁止项**：禁止任何物理外键；不得修改 `conversations` 表结构或 `agent_status` 枚举；不改 `backend/app/services/**`、`backend/app/api/**` 或 `frontend/**`。

## Global Constraints

- Zero physical foreign keys across all tables, ORM models, and migrations (`AGENTS.md` §3, `SPEC.md` §8.3).
- `conversations` table columns and `agent_status` enum remain untouched (`SPEC.md` §8.2).
- `uq_messages_user_client_message` is a unique partial index on `(user_id, client_message_id) WHERE client_message_id IS NOT NULL` (`SPEC.md` §8.3).
- `ix_turns_active_conversation_turn_no_desc` is a partial index on `(user_id, conversation_id, turn_no DESC) WHERE status = 'normal' AND is_active = TRUE` (`SPEC.md` §8.3).
- `user` messages keep `turn_id IS NULL` and `request_message_id IS NULL` (`SPEC.md` §8.3).
- Real PostgreSQL verification required (`AGENTS.md` §3); no SQLite mocks for PG indexes or queries.

## Review Focus

- `alembic downgrade -1` followed by `alembic upgrade head` restoring and recreating both indexes cleanly with zero physical FKs (`pg_constraint` `contype = 'f'` empty).
- Inserting the same `client_message_id` for the same `user_id` across two different conversations raising PostgreSQL `UniqueViolationError` on `uq_messages_user_client_message`, while two different users may use the same `client_message_id`.
- `MessageRepository.list_step_messages_for_turns` returning strictly `status = 'normal'` messages belonging to the requested `(user_id, conversation_id)` and requested `turn_ids` (ignoring cross-conversation or soft-deleted `turn_id`s without leaking data).
- `TurnRepository.list_active_page_desc` excluding soft-deleted and `is_active = FALSE` turns and correctly handling `before_turn_no` boundary (strictly `< before_turn_no`).
- `TurnRepository.get_turn_stream_state` returning `None` when either the conversation OR the turn is soft-deleted or belongs to another user.

---

### Task 1: Reversible Alembic Migration & ORM Index Alignment

**Files:**
- Create: `backend/app/db/migrations/versions/20261205_0004_fix_phase1_f8_indexes.py`
- Modify: `backend/app/db/models/message.py`
- Modify: `backend/app/db/models/turn.py`
- Test: `backend/tests/unit/db/test_models.py`, `backend/tests/integration/db/test_migrations.py`

**Interfaces:**
- Consumes: Revision `20261205_0003_fix_phase1_turns`
- Produces: Revision `20261205_0004_fix_phase1_f8_indexes` (new Alembic head), updated ORM `__table_args__` indexes.

- [ ] **Step 1: Write failing migration & ORM metadata tests**

1. In `backend/tests/unit/db/test_models.py`, assert `Message.__table__.indexes` contains `uq_messages_user_client_message` (columns `user_id`, `client_message_id`, `unique=True`) and does NOT contain `uq_messages_user_conversation_client_message`; assert `Turn.__table__.indexes` contains `ix_turns_active_conversation_turn_no_desc`; assert `Base.metadata` has 0 foreign keys.
2. In `backend/tests/integration/db/test_migrations.py`, add a real-PG test verifying `upgrade head` creates `uq_messages_user_client_message` and `ix_turns_active_conversation_turn_no_desc`, drops `uq_messages_user_conversation_client_message`, keeps 0 `contype = 'f'` constraints, and `downgrade -1` -> `upgrade head` succeeds cleanly.

- [ ] **Step 2: Run tests to verify they fail**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/unit/db/test_models.py backend/tests/integration/db/test_migrations.py -v`
Expected: FAIL (new indexes not found).

- [ ] **Step 3: Create migration `20261205_0004_fix_phase1_f8_indexes.py` and update ORM models**

Implement `upgrade()` and `downgrade()` using `op.drop_index` / `op.create_index` with `postgresql_where`, and mirror the exact index definitions in `backend/app/db/models/message.py` and `backend/app/db/models/turn.py`.

- [ ] **Step 4: Run migration & ORM tests against real PostgreSQL**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/unit/db/test_models.py backend/tests/integration/db/test_migrations.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/db/migrations/versions/20261205_0004_fix_phase1_f8_indexes.py backend/app/db/models/message.py backend/app/db/models/turn.py backend/tests/unit/db/test_models.py backend/tests/integration/db/test_migrations.py
git commit -m "feat(db): add user-scoped client_message_id index and active-turn pagination index"
```

---

### Task 2: Extend Repositories for Turn-First Queries, Atomic Creation & Turn Stream State

**Files:**
- Modify: `backend/app/db/entities.py`
- Modify: `backend/app/db/repositories/conversations.py`
- Modify: `backend/app/db/repositories/turns.py`
- Modify: `backend/app/db/repositories/messages.py`
- Modify: `backend/app/db/__init__.py`
- Test: `backend/tests/integration/db/test_repositories.py`, `backend/tests/integration/db/test_concurrency.py`

**Interfaces:**
- Consumes: `TurnStreamState` from `backend/app/agent/models.py` (P08)
- Produces:
  - `ConversationWithActiveTurn(FrozenModel)` in `entities.py`: `conversation: ConversationRecord`, `active_turn_id: int | None`
  - `ConversationRepository.create_running_for_user(user_id: int, command: CreateConversation) -> ConversationRecord`
  - `ConversationRepository.get_normal_with_active_turn(user_id: int, conversation_id: int) -> ConversationWithActiveTurn | None` (single `LEFT JOIN LATERAL` MVCC query)
  - `MessageRepository.find_by_user_client_message_id(user_id: int, client_message_id: UUID) -> MessageRecord | None` (searches across all conversations & statuses for that user so Service distinguishes replay vs `409 client_message_id_conflict`)
  - `MessageRepository.list_by_ids(user_id: int, conversation_id: int, message_ids: Sequence[int]) -> tuple[MessageRecord, ...]`
  - `MessageRepository.list_step_messages_for_turns(user_id: int, conversation_id: int, turn_ids: Sequence[int]) -> tuple[MessageRecord, ...]` (`status = 'normal'`, `turn_id IN turn_ids`, `ORDER BY sequence_no ASC`)
  - `TurnRepository.list_active_page_desc(user_id: int, conversation_id: int, *, before_turn_no: int | None, limit: int) -> tuple[TurnRecord, ...]`
  - `TurnRepository.get_running_turn_id(user_id: int, conversation_id: int) -> int | None`
  - `TurnRepository.get_turn_stream_state(user_id: int, conversation_id: int, turn_id: int) -> TurnStreamState | None` (single JOIN checking both `Conversation.status == 'normal'` and `Turn.status == 'normal'`)
  - `TurnRepository.mark_completed(..., *, final_message_id: int, first_token_at: datetime | None, finished_at: datetime | None = None) -> TurnRecord | None` (persists explicit `finished_at` when provided, else `func.clock_timestamp()`)

- [ ] **Step 1: Write failing real-PostgreSQL repository & concurrency tests**

Add tests in `backend/tests/integration/db/test_repositories.py` and `backend/tests/integration/db/test_concurrency.py` covering:
1. `create_running_for_user` creates a `running` conversation with `agent_started_at IS NOT NULL`.
2. `get_normal_with_active_turn` returns `active_turn_id` when running and `None` when idle/completed.
3. `find_by_user_client_message_id` finds messages across conversations and across soft-deleted rows; cross-conversation duplicate `client_message_id` for same user hits `IntegrityError` while different users succeed.
4. `list_active_page_desc` paginates descending with `before_turn_no`, skips inactive & deleted turns; `list_by_ids` and `list_step_messages_for_turns` enforce tenant + conversation isolation and `sequence_no ASC`.
5. `get_turn_stream_state` returns `TurnStreamState` for valid normal turn and `None` if conversation or turn is soft-deleted or owned by another user.
6. `mark_completed(..., finished_at=explicit_dt)` stores the exact UTC timestamp.

- [ ] **Step 2: Run DB tests to verify they fail**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/integration/db/test_repositories.py backend/tests/integration/db/test_concurrency.py -v`
Expected: FAIL (`AttributeError` on new methods).

- [ ] **Step 3: Implement entity and repository methods**

Implement the exact methods in `entities.py`, `conversations.py`, `turns.py`, `messages.py`, and export `ConversationWithActiveTurn` from `backend/app/db/__init__.py`.

- [ ] **Step 4: Run all DB unit & integration tests + lint + mypy on `backend/app/db`**

Run: `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/unit/db backend/tests/integration/db -v && uv run ruff check backend/app/db && uv run mypy backend/app/db`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/db backend/tests/unit/db backend/tests/integration/db
git commit -m "feat(db): add Turn-First pagination, batch message, and turn stream repositories"
```

---

## Verification & Handoff

- Run `uv run ruff check backend/app/db`, `uv run mypy backend/app/db`, and `ALL_PROXY="" all_proxy="" uv run pytest backend/tests/unit/db backend/tests/integration/db -v`.
- Handoff to **P10**: All DB indexes, entities, and repository methods required by `MessageSubmissionService`, `ConversationService`, `RepositoryMessagePersistence`, and `ConversationStreamingService` are verified on real PostgreSQL.
