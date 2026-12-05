# fix-phase1 / Plan 11: F8 Frontend Turn-First Store, Pagination & UI Refactor Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Refactor the Vue 3 frontend to consume F8 Turn-First contracts cleanly: delete `useMessageStore` and `sessionStorage` streaming snapshots, make `useTurnStore` the single source of truth with reverse turn pagination + immediate single-batch `GET /messages?turn_id=...` hydration, unify sending on `POST /api/v1/conversations`, settle terminal SSE events in-place with zero full reloads, remove conversation-level total token usage, and render turn failures inline under the failed turn card.

**Architecture:** Replace dual `messages` + `turns` stores with a single `useTurnStore` holding `TurnViewModel[]` (`TurnResponse` + hydrated `messages` + `messagesLoaded`) ordered `turn_no ASC`, paired with a thin `useConversationStreamStore` keyed by `(conversationId, turnId)`. Opening a conversation fires `conversations.select` + `turns.loadLatest` in parallel (fast first paint from `user_message` + `final_message`), immediately followed by 1 batch `GET /messages?turn_id=...` so tool accordions expand instantaneously. Scrolling to the top loads older turns with `scrollHeight`/`scrollTop` anchoring.

**Tech Stack:** Vue 3, TypeScript strict (`noUncheckedIndexedAccess`), Pinia, Vue Router, Element Plus, Vitest.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v2.0 §8.4–§8.6)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P08 已完成（契约与 Golden Schema 已冻结）
- **并行性**：Wave 7，可与 P09（DB）并行；独占 `frontend/src/**` 与 `frontend/tests/**`。
- **独占路径**：
  - `frontend/src/types/api.ts`、`frontend/src/types/streaming.ts`
  - `frontend/src/api/http.ts`
  - Delete: `frontend/src/stores/messages.ts`、`frontend/src/stores/snapshot.ts`、`frontend/tests/streaming/snapshot.test.ts`
  - `frontend/src/stores/turns.ts`、`frontend/src/stores/stream-reducer.ts`、`frontend/src/stores/conversation-stream.ts`、`frontend/src/stores/conversations.ts`、`frontend/src/stores/index.ts`
  - `frontend/src/composables/useConversationStreaming.ts`、`frontend/src/composables/useAuthLifecycle.ts`
  - `frontend/src/components/message-list-model.ts`、`frontend/src/components/AppMessageList.vue`、`frontend/src/components/AppAgentLoop.vue`
  - `frontend/src/views/useConversationWorkspace.ts`、`frontend/src/views/ConversationWorkspaceView.vue`
  - `frontend/tests/**`
- **禁止项**：禁止 `any`/`as any`/非空断言滥用；不得使用 `sessionStorage` 存流式快照；不得在 `[DONE]`/`failed` 触发全量 `listTurns` 重载；不得修改 `backend/**` 或 `frontend/e2e/**`（归属 P12）。

## Global Constraints

- TypeScript `strict` and `noUncheckedIndexedAccess` remain enabled; all external HTTP/SSE JSON is runtime-validated from `unknown` (`AGENTS.md` §4).
- `useMessageStore` (`messages.ts`) and `StreamSnapshotRepository` (`snapshot.ts`) are deleted completely (`SPEC.md` §8.6).
- Sending from draft (`/`) or existing conversation (`/c/:id`) uses `POST /api/v1/conversations` with `{ conversation_id, content, client_message_id }` (`SPEC.md` §8.4, §8.6).
- After every `GET /turns` page (initial or `loadOlder`), if `items.length > 0`, `useTurnStore` immediately triggers **1 single batch** `GET /messages?turn_id=...` for that page's `turn.id`s (zero N+1, no click-to-fetch delay) (`SPEC.md` §8.6).
- Terminal SSE events (`[DONE]` and `agent.loop.failed`) settle the turn in-place using event payload fields (`final_message_id`, `usage`, `model_calls`, `tool_calls`, `first_token_at`, `finished_at`, `code`, `message`) with **0 HTTP reload requests**; only `agent.stream.reset` / corrupt event reloads the single turn (`GET .../turns/{turn_id}` + `GET .../messages?turn_id={turn_id}` + `GET /conversations/{id}`) (`SPEC.md` §8.6).
- Header `[data-testid="conversation-token-usage"]` is removed; only per-turn `[data-testid="turn-token-usage"]` remains (hidden when `usage === null`) (`SPEC.md` §8.6).
- Turn failure errors render inline inside the failed turn card (`role="alert"`, semantic CSS tokens, icon + message); top `AppStatusBanner` no longer shows `failed` history banners (`SPEC.md` §8.6).

## Review Focus

- Rapid conversation switching while batch `GET /messages?turn_id=...` is in flight: stale batch response from Conversation A must be ignored via request version token and never pollute Conversation B.
- Concurrent batch `GET /messages?turn_id=...` completing while a running turn has already received newer `agent.message.persisted` SSE events: merge by `message.id` (`sequence_no ASC`) so newly streamed persisted steps are never overwritten/lost.
- Prepending older turns on scroll-to-top (`loadOlder`) preserving scroll anchor (`scrollTop += newScrollHeight - prevScrollHeight`) and guarding against duplicate concurrent `loadOlder` calls.
- Draft first-turn submission (`POST /api/v1/conversations` → `router.replace("/c/:id")`): route watcher must NOT re-trigger `openConversation` and kill the newly opened SSE stream.
- Refreshing a running conversation with `after=0-0` Redis replay: already-persisted `assistant` / `tool` steps deduplicate cleanly by `message.id` and `tool_call_id` without duplicate bubbles or tool cards.

---

### Task 1: Update Runtime Parsers, API Client & Shared Frontend Test Fixtures

**Files:**
- Modify: `frontend/src/types/api.ts`
- Modify: `frontend/src/types/streaming.ts`
- Modify: `frontend/src/api/http.ts`
- Modify: `frontend/tests/streaming/fixtures.ts`、`frontend/tests/streaming/fakes.ts`
- Test: `frontend/tests/streaming/contracts.test.ts`

**Interfaces:**
- Consumes: Frozen F8 contracts from P08 (`docs/contracts/phase1/http-golden.json`, `sse-golden.json`)
- Produces:
  - `ConversationResponse` (no `events_url`, adds `active_turn_id: EntityId | null`)
  - `ConversationSubmitRequest { conversation_id?: EntityId | null; content: string; client_message_id: string; title?: string | null }`
  - `TurnUserMessageResponse`, `TurnStepMessageResponse`, `TurnResponse` (adds `events_url`, `user_message`, `final_message`), `TurnListResponse { items, next_cursor, has_more, active_turn_id }` (no `total_usage`), `TurnSubmissionResponse { conversation, turn }`, `TurnMessagesResponse { items }`
  - `AgentEventEnvelope` (no `request_message_id`), `PublicStreamMessage` (= `TurnStepMessageResponse`), `LoopCompletedData` & `LoopFailedData` (with `model_calls`, `tool_calls`, `first_token_at`, `finished_at`)
  - `ApiClient`: `submitConversationTurn(input)`, `listTurns(conversationId, query?)`, `getTurn(conversationId, turnId)`, `listTurnMessages(conversationId, turnIds)` (removes `createConversation`, `submitMessage`, `listMessages`)

- [ ] **Step 1: Write failing contract parser tests**

Update `frontend/tests/streaming/contracts.test.ts` to validate all F8 golden payloads and reject legacy shapes (e.g., `ConversationResponse` with `events_url`, `TurnListResponse` with `total_usage`, `AgentEventEnvelope` with `request_message_id`).

- [ ] **Step 2: Run contract tests to verify they fail**

Run: `pnpm --dir frontend test -- tests/streaming/contracts.test.ts`
Expected: FAIL

- [ ] **Step 3: Implement updated types, runtime parsers, `ApiClient` methods, and shared fakes/fixtures**

Update `api.ts`, `streaming.ts`, `http.ts`, `fixtures.ts`, and `fakes.ts`. Ensure `listTurnMessages` encodes repeated query params `?turn_id=...&turn_id=...`.

- [ ] **Step 4: Run contract tests**

Run: `pnpm --dir frontend test -- tests/streaming/contracts.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/types frontend/src/api/http.ts frontend/tests/streaming/contracts.test.ts frontend/tests/streaming/fixtures.ts frontend/tests/streaming/fakes.ts
git commit -m "feat(frontend): update runtime parsers and API client for F8 Turn-First contracts"
```

---

### Task 2: Replace `useMessageStore` & `snapshot.ts` with Unified `useTurnStore` & Per-Turn Stream Store

**Files:**
- Delete: `frontend/src/stores/messages.ts`、`frontend/src/stores/snapshot.ts`、`frontend/tests/streaming/snapshot.test.ts`
- Modify: `frontend/src/stores/turns.ts`
- Modify: `frontend/src/stores/stream-reducer.ts`
- Modify: `frontend/src/stores/conversation-stream.ts`
- Modify: `frontend/src/stores/conversations.ts`
- Modify: `frontend/src/stores/index.ts`
- Modify: `frontend/src/composables/useConversationStreaming.ts`、`frontend/src/composables/useAuthLifecycle.ts`
- Test: `frontend/tests/streaming/reducer.test.ts`、`frontend/tests/streaming/store.test.ts`、`frontend/tests/ui/conversations-store.test.ts`、`frontend/tests/auth/lifecycle.test.ts`

**Interfaces:**
- Consumes: Task 1 types & `ApiClient`
- Produces:
  - `TurnViewModel` (`TurnResponse & { messages: readonly TurnStepMessageResponse[]; messagesLoaded: boolean }`)
  - `useTurnStore`: `forConversation`, `hasMoreForConversation`, `isLoadingInitial`, `isLoadingOlder`, `activeTurnIdForConversation`, `loadLatest(cid, api?)`, `loadOlder(cid, api?)`, `reloadTurn(cid, turnId, api?)`, `upsertTurn(turn)`, `appendStepMessage(cid, turnId, msg)`, `applyTurnUsage(cid, turnId, usage)`, `markTurnCompleted(cid, turnId, data)`, `markTurnFailed(cid, turnId, data)`, `clearConversation(cid)`, `clearAll()`
  - `useConversationStreamStore`: `submitTurn(conversationId, content, clientMessageId, runtime?)`, `startTurn(cid, turnId, eventsUrl, runtime?)`, `resumeTurn(cid, turnId, eventsUrl, runtime?)`, `stop()` (zero `sessionStorage`, zero `reload_messages`)
  - `useConversationStreaming`: `turns`, `hasMoreTurns`, `loadingTurns`, `loadingOlderTurns`, `inputEnabled`, `send(content)`, `selectConversation(cid)`, `loadOlderTurns()`, `disconnect()`

- [ ] **Step 1: Write failing reducer & store tests**

Update `reducer.test.ts`, `store.test.ts`, `conversations-store.test.ts`, and `lifecycle.test.ts` covering:
1. `loadLatest` writes turns immediately and immediately issues 1 batch `listTurnMessages(cid, turnIds)`; `loadOlder` prepends older turns in `turn_no ASC` order and issues 1 batch `listTurnMessages` for older IDs only.
2. Stale `listTurnMessages` response after switching conversations is ignored; concurrent `appendStepMessage` during batch hydration merges by `message.id` without losing streamed steps.
3. `[DONE]` and `agent.loop.failed` settle `useTurnStore` and `useConversationStore` in-place with **0** `listTurns` / `getTurn` calls.
4. `agent.stream.reset` and corrupt event trigger single-turn `reloadTurn` (`getTurn` + `listTurnMessages([turnId])`) + `conversations.refresh(cid)`.
5. `submitTurn(null, ...)` and `submitTurn(cid, ...)` both call `api.submitConversationTurn`.
6. No `sessionStorage` reads or writes occur anywhere.

- [ ] **Step 2: Run store & reducer tests to verify they fail**

Run: `pnpm --dir frontend test -- tests/streaming tests/ui/conversations-store.test.ts tests/auth/lifecycle.test.ts`
Expected: FAIL

- [ ] **Step 3: Delete `messages.ts`/`snapshot.ts` and implement Turn-First stores & composables**

Remove `messages.ts`, `snapshot.ts`, `snapshot.test.ts`, implement `turns.ts`, `stream-reducer.ts`, `conversation-stream.ts`, `conversations.ts`, `useConversationStreaming.ts`, `useAuthLifecycle.ts`, and update `stores/index.ts`.

- [ ] **Step 4: Run store & reducer tests**

Run: `pnpm --dir frontend test -- tests/streaming tests/ui/conversations-store.test.ts tests/auth/lifecycle.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -A frontend/src/stores frontend/src/composables frontend/tests/streaming frontend/tests/ui/conversations-store.test.ts frontend/tests/auth/lifecycle.test.ts
git commit -m "feat(frontend): unify Turn store with batch message hydration and zero-reload SSE"
```

---

### Task 3: Refactor Turn List Rendering, Scroll-Up Pagination, Inline Errors & Workspace View

**Files:**
- Modify: `frontend/src/components/message-list-model.ts`
- Modify: `frontend/src/components/AppMessageList.vue`
- Modify: `frontend/src/components/AppAgentLoop.vue`
- Modify: `frontend/src/views/useConversationWorkspace.ts`
- Modify: `frontend/src/views/ConversationWorkspaceView.vue`
- Test: `frontend/tests/ui/message-list-model.test.ts`、`frontend/tests/ui/rendering.test.ts`、`frontend/tests/ui/component-interactions.test.ts`、`frontend/tests/ui/workspace.test.ts`

**Interfaces:**
- Consumes: Task 2 `useTurnStore`, `useConversationStreaming`, `useConversationStreamStore`
- Produces:
  - `buildTurnListEntries(turns, activeTurnId, streamingMessages, liveTools) -> readonly MessageListEntry[]` (renders from `TurnViewModel[]`; uses `turn.messages` when present and falls back to `turn.final_message` for instant first paint before batch hydration finishes; attaches `turn.turn_status`, `turn.error`, `turn.usage` to each loop entry)
  - `AppMessageList.vue`: top scroll-sentinel + `"加载更早对话"` button (`hasMore`, `loadingOlder`, `@load-older`) with `scrollHeight`/`scrollTop` anchor preservation before/after prepend.
  - `AppAgentLoop.vue`: inline turn error block (`role="alert"`, `[data-testid="turn-error"]`, icon + error text using semantic CSS tokens) when `error !== null`; per-turn `[data-testid="turn-token-usage"]` hidden when `usage === null`.
  - `ConversationWorkspaceView.vue` & `useConversationWorkspace.ts`: removes `[data-testid="conversation-token-usage"]` from header, removes global `failed` `AppStatusBanner`, unifies draft & follow-up `sendMessage`, skips redundant `openConversation` on draft `router.replace`.

- [ ] **Step 1: Write failing UI & workspace tests**

Update `message-list-model.test.ts`, `rendering.test.ts`, `component-interactions.test.ts`, and `workspace.test.ts` covering:
1. First paint from `user_message` + `final_message` before `messagesLoaded`, followed by full step rendering (tool calls + outputs) after batch hydration.
2. Per-turn `[data-testid="turn-token-usage"]` renders when non-null and hides when `null`; header no longer renders `[data-testid="conversation-token-usage"]`.
3. Failed turn renders inline `[data-testid="turn-error"]` (`role="alert"`) under that turn card, and workspace `status` banner does NOT show `kind: "failed"`.
4. Draft `sendMessage` calls `POST /api/v1/conversations` once (no separate `createConversation`), routes to `/c/:id`, and does not disconnect or re-open the active stream.
5. `hasMore === true` renders `"加载更早对话"` trigger and emits `load-older`.

- [ ] **Step 2: Run UI tests to verify they fail**

Run: `pnpm --dir frontend test -- tests/ui`
Expected: FAIL

- [ ] **Step 3: Implement UI components and workspace view refactoring**

Update `message-list-model.ts`, `AppMessageList.vue`, `AppAgentLoop.vue`, `useConversationWorkspace.ts`, and `ConversationWorkspaceView.vue`. Keep all colors on semantic CSS tokens from `tokens.css` and preserve keyboard/screen-reader accessibility (`aria-live="off"` on token usage, `role="alert"` on turn errors).

- [ ] **Step 4: Run full frontend gates (`typecheck`, `test`, `build`)**

Run:
```bash
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```
Expected: 0 TypeScript errors, all Vitest suites pass, Vite production build succeeds.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components frontend/src/views frontend/tests/ui
git commit -m "feat(frontend): render Turn-First list with scroll-up pagination and inline turn errors"
```

---

## Verification & Handoff

- Run `pnpm --dir frontend typecheck && pnpm --dir frontend test && pnpm --dir frontend build`.
- Handoff to **P12**: Frontend is fully migrated to F8 Turn-First architecture and ready for full-stack Playwright E2E and static bundle rebuild.
