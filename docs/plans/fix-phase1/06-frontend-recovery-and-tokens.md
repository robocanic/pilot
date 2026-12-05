# fix-phase1 / Plan 06: Frontend Stream Recovery, Turn Usage Store & Live Token UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consume the frozen `turn_id` and `usage` HTTP/SSE contracts in the Vue 3 frontend, fix F1 so `STREAM_RESET` / `corrupt_event` refreshes Conversation state and never deadlocks the composer, and display live per-turn and conversation cumulative Token usage cleanly across streaming and page reloads.

**Architecture:** Keep strict runtime parsing at the transport boundary (`frontend/src/types/api.ts`, `streaming.ts`), hold cross-component turn usage in Pinia (`turns` store or extended `messages` store keyed by `conversationId` + `requestMessageId`), merge live `stream-reducer` `usage` onto persisted turn summaries in `message-list-model.ts`, and render accessible metadata inside `AppAgentLoop.vue` and the workspace header using existing CSS tokens.

**Tech Stack:** Vue 3 (`<script setup lang="ts">`), TypeScript strict (`noUncheckedIndexedAccess`), Pinia, Vitest, Vue Test Utils.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0, §2.3, §3 F1)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P01（契约冻结与公共模型）完成并交接冻结的 `http-golden.json` / `sse-golden.json`。
- **并行性**：Wave 2，可与 P02、P03、P04、P05 并行开发（依赖冻结契约与测试 Fake transport）。
- **独占路径**：
  - `frontend/src/**`
  - `frontend/tests/**`
- **禁止项**：禁止使用 `any`、`as any`、双重断言或未经 runtime parser 校验的 `response.json()`；禁止散落裸颜色值或裸 `fetch`/`EventSource`；禁止新增重新生成/取消生成交互按钮；禁止修改 `backend/**` 或 `frontend/e2e/**`。

## Global Constraints

- TypeScript `strict` and `noUncheckedIndexedAccess` must not be weakened (`AGENTS.md` §4).
- All external JSON (HTTP & SSE) must pass strict `assertOnlyKeys` + typed parsers before entering stores (`AGENTS.md` §4).
- `usage === null` must hide token UI completely — NEVER render misleading `"0 tokens"` (`SPEC.md` §2.3).
- `STREAM_RESET` and `corrupt_event` MUST trigger Conversation refresh (`reload_conversation`) so `conversations.current.agent_status` syncs with backend and unlocks the composer when the turn is no longer running (`SPEC.md` §3 F1).
- Use semantic CSS tokens from `frontend/src/styles/tokens.css`, ≥ 4.5:1 contrast, and avoid noisy `aria-live` announcements on every streaming update (`AGENTS.md` §4).

## Review Focus

- `parseTurnUsage` rejecting negative integers (`-1`), floats (`1.5`), or missing keys (`total_tokens` omitted) with `ValidationError`.
- `parseAgentEventEnvelope` rejecting events with missing or invalid `turn_id` (`"0"`, `null`) and rejecting `agent.message.persisted` (`message_kind: "tool"`) with non-null `usage`.
- `sessionStorage` containing an old pre-`fix-phase1` snapshot (missing `turnId` / `usage`): `snapshots.restore(...)` must discard it safely and return `null` without throwing.
- `STREAM_RESET` arriving while `conversations.current.agent_status === "running"` when backend has already transitioned to `"idle"`: composer `inputEnabled` must become `true` after `reload_conversation` finishes.
- Conversation with 1 turn that returned `usage: null` and 1 turn that returned `usage: { input_tokens: 100, output_tokens: 50, total_tokens: 150 }`: Turn 1 hides its token badge, Turn 2 shows its badge, and conversation total displays `150` (not `NaN`).

---

### Task 1: Update Runtime Types, Parsers & `apiClient.listTurns`

**Files:**
- Modify: `frontend/src/types/api.ts:89-374`
- Modify: `frontend/src/types/streaming.ts`
- Modify: `frontend/src/types/index.ts`
- Modify: `frontend/src/api/http.ts`
- Test: `frontend/tests/streaming/contracts.test.ts`

**Interfaces:**
- Consumes: P01 frozen `http-golden.json` & `sse-golden.json`
- Produces:
  - `TurnStatus = "running" | "completed" | "failed"`
  - `TurnUsage = Readonly<{ input_tokens: number; output_tokens: number; total_tokens: number }>`
  - `TurnResponse` & `TurnListResponse` + `parseTurnUsage`, `parseTurnResponse`, `parseTurnListResponse`
  - Updated `MessageResponse` (`turn_id: EntityId | null`), `MessageSubmissionResponse` (`turn: TurnResponse`), `AgentEventEnvelope` (`turn_id: EntityId`), `MessagePersistedData` / `LoopCompletedData` / `LoopFailedData` (`usage: TurnUsage | null`)
  - `ApiClient.listTurns(conversationId: EntityId): Promise<TurnListResponse>`

- [ ] **Step 1: Write the failing runtime parser tests**

Add unit tests covering:
```ts
it("parses TurnListResponse and MessageSubmissionResponse with turn_id and usage", () => {
  const turns = parseTurnListResponse(validTurnListJson);
  expect(turns.items[0]?.usage).toEqual({ input_tokens: 120, output_tokens: 45, total_tokens: 165 });
  expect(turns.total_usage?.total_tokens).toBe(165);
  expect(() => parseTurnUsage({ input_tokens: -1, output_tokens: 0, total_tokens: 0 }, "usage")).toThrow(ValidationError);
});

it("rejects SSE envelopes with invalid turn_id or non-null tool usage", () => {
  expect(() => parseIncomingSseEvent(toolPersistedWithUsage)).toThrow(ValidationError);
  expect(() => parseIncomingSseEvent(streamResetWithZeroTurnId)).toThrow(ValidationError);
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pnpm --dir frontend test`
Expected: FAIL (`parseTurnListResponse` / `parseTurnUsage` not defined).

- [ ] **Step 3: Implement parsers in `frontend/src/types/api.ts`, `streaming.ts` and `listTurns` in `http.ts`**

Validate non-negative integers via `Number.isInteger(n) && n >= 0`. Ensure `parseMessageSubmissionResponse` checks `turn.conversation_id === conversation.id && turn.request_message_id === userMessage.id`. Add `listTurns(conversationId: EntityId)` in `ApiClient` calling `GET /api/v1/conversations/${encodeURIComponent(conversationId)}/turns`.

- [ ] **Step 4: Run tests and typecheck**

Run: `pnpm --dir frontend typecheck && pnpm --dir frontend test`
Expected: Parser tests PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/types frontend/src/api/http.ts frontend/tests
git commit -m "feat(frontend): add Turn, TurnUsage, and turn_id runtime parsers and API client"
```

---

### Task 2: Fix `stream-reducer` / `conversation-stream` Reset Recovery & Track Live/Historical Turn Usage

**Files:**
- Modify: `frontend/src/stores/stream-reducer.ts:45-352`
- Modify: `frontend/src/stores/snapshot.ts`
- Modify: `frontend/src/stores/conversation-stream.ts:70-277`
- Modify: `frontend/src/stores/messages.ts` (or create `frontend/src/stores/turns.ts` & export in `stores/index.ts`)
- Modify: `frontend/src/composables/useConversationStreaming.ts:50-70`
- Test: `frontend/tests/streaming/reducer.test.ts`
- Test: `frontend/tests/streaming/snapshot.test.ts`
- Test: `frontend/tests/streaming/store.test.ts`

**Interfaces:**
- Consumes: `TurnResponse`, `TurnUsage`, `ApiClient.listTurns` (from Task 1)
- Produces:
  - `ConversationStreamState` extended with `turnId: EntityId | null` and `usage: TurnUsage | null`
  - `StreamEffect` extended with `Readonly<{ type: "reload_conversation" }>`
  - `useTurnStore()` (or `messages` store methods): `loadForConversation(conversationId, api?)`, `upsertTurn(turn)`, `updateUsage(conversationId, requestMessageId, usage)`, `usageByRequestMessageId(conversationId)`, `totalUsageForConversation(conversationId)`

- [ ] **Step 1: Write the failing reducer, snapshot & reset-recovery store tests**

Add tests verifying:
```ts
it("updates live usage on assistant persisted and loop completed", () => {
  // Reduce agent.message.persisted(assistant, usage={10,5,15}) -> state.usage === {10,5,15}
  // Reduce agent.loop.completed(usage={30,12,42}) -> state.usage === {30,12,42}
});

it("refreshes conversation state on STREAM_RESET and corrupt_event so composer unlocks", async () => {
  // Start stream while conversations.current.agent_status === "running"
  // Mock api.getConversation returning agent_status === "idle"
  // Feed agent.stream.reset -> assert reload_conversation executed and conversations.inputEnabled && stream.inputEnabled === true
});

it("discards legacy sessionStorage snapshots missing turnId/usage cleanly", () => {
  expect(snapshots.restore(userId, convId, reqId)).toBeNull();
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pnpm --dir frontend test`
Expected: FAIL

- [ ] **Step 3: Implement `stream-reducer.ts`, `snapshot.ts`, `conversation-stream.ts`, `turns.ts` & `useConversationStreaming.ts`**

1. Add `turnId` and `usage` to `ConversationStreamState`; enforce `event.turn_id === state.turnId` in `assertEnvelopeMatchesState` whenever `state.turnId !== null`; adopt `event.turn_id` on `agent.loop.started` if `turnId` was `null` during cold resume.
2. Add `{ type: "reload_conversation" }` to `applyReset` effects; in `conversation-stream.ts`, execute `conversations.select(conversationId)` (updating `conversations.current` & `items` without breaking active view) and `turns.loadForConversation(conversationId, runtime.api)` on both `reload_conversation` and `handleCorruptEvent`.
3. On `submitMessage`, immediately store `result.turn` in the turns store and pass `result.turn.id` to `start(...)`. On `selectConversation`, load turns alongside messages (`await Promise.all([messages.loadAll(id), turns.loadForConversation(id)])`).

- [ ] **Step 4: Run tests and typecheck**

Run: `pnpm --dir frontend typecheck && pnpm --dir frontend test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/stores frontend/src/composables frontend/tests
git commit -m "feat(frontend): fix reset conversation refresh and track live/historical turn usage"
```

---

### Task 3: Render Live Per-Turn & Conversation Cumulative Token Usage in UI

**Files:**
- Modify: `frontend/src/components/message-list-model.ts:39-125`
- Modify: `frontend/src/components/AppAgentLoop.vue:12-104`
- Modify: `frontend/src/components/AppMessageList.vue`
- Modify: `frontend/src/views/useConversationWorkspace.ts`
- Modify: `frontend/src/views/ConversationWorkspaceView.vue`
- Modify: `frontend/src/styles/global.css` (using existing `tokens.css` variables only)
- Test: `frontend/tests/ui/message-list-model.test.ts`
- Test: `frontend/tests/ui/rendering.test.ts`
- Test: `frontend/tests/ui/workspace.test.ts`

**Interfaces:**
- Consumes: `TurnUsage`, `useTurnStore` / `useConversationStreamStore` (from Task 2)
- Produces:
  - `MessageListAgentLoopEntry.usage: TurnUsage | null`
  - `AppAgentLoop` prop `usage?: TurnUsage | null` rendering accessible footer `data-testid="turn-token-usage"` (hidden when `usage == null`)
  - Workspace header/meta badge `data-testid="conversation-token-usage"` showing cumulative conversation tokens (hidden when `totalUsage == null`)

- [ ] **Step 1: Write the failing component tests**

Add component tests verifying:
```ts
it("renders per-turn token usage when present and hides it when null", () => {
  // Mount AppAgentLoop with usage={ input_tokens: 120, output_tokens: 45, total_tokens: 165 }
  // Assert text contains "165" / "120" / "45"
  // Mount AppAgentLoop with usage=null -> assert [data-testid="turn-token-usage"] does not exist
});

it("updates conversation cumulative token usage live and ignores null-usage turns", () => {
  // Turn 1 usage=null, Turn 2 live usage={100, 50, 150} -> badge displays 150 tokens
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pnpm --dir frontend test`
Expected: FAIL

- [ ] **Step 3: Implement token usage rendering in `message-list-model.ts`, `AppAgentLoop.vue`, `AppMessageList.vue`, and `ConversationWorkspaceView.vue`**

Format token display cleanly (e.g., `Tokens: 165（输入 120 · 输出 45）` with `aria-live="off"` on streaming numbers to avoid screen-reader chatter), styled strictly via semantic tokens in `tokens.css`. Never render when `usage === null`.

- [ ] **Step 4: Run full frontend verification gate**

Run:
```bash
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```
Expected: All 3 commands PASS with 0 errors.

- [ ] **Step 5: Commit & Record Handoff**

```bash
git add frontend/src frontend/tests
git commit -m "feat(frontend): display live and historical per-turn and conversation token usage"
```

## 验收与交接

- 待 P06 完成后回填：`typecheck` / `test` / `build` 实际结果，以及 UI 可访问名称与 `data-testid`（`turn-token-usage`、`conversation-token-usage`），供 P07 编写 E2E 断言。
