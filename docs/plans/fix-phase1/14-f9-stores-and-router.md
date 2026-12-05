# fix-phase1 / Plan 14: F9 Store & Router Boundary Governance Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Close Router gaps (catch-all 404 route, positive integer constraint on `/c/:conversationId`, `App.vue` retry redirect closure, unified route sync without `skipNextOpenConversationId`) and clean up Pinia Stores (move `EventSource` subscription out of reactive state, add SSE 401/404 single-flight disconnect probe, remove dead error/alias fields, fix `conversations.refresh` ordering, add `turns.buckets` LRU cap, and remove redundant `useConversationStreaming` + `useConversationWorkspace` overlap).

**Architecture:** Tighten `router/index.ts` with regex route params and a `not-found` catch-all route rendered via `NotFoundView.vue`. Hold active SSE subscriptions in a non-reactive module-scoped map (`Map<object, BaseStreamSubscription>`) keyed by store instance, keeping Pinia state pure and serializable. Converge `inputEnabled`, `activeTurnId`, and conversation/turn orchestration cleanly with single sources of truth and L2 Toast error reporting for one-shot actions.

**Tech Stack:** Vue 3, TypeScript strict (`noUncheckedIndexedAccess`), Pinia, Vue Router 5, Vitest.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v3.0 §9.3, §9.4 SSE probe, §9.6)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`completed`
- **前置**：P13 已完成（`src/errors/` 与加固后的 `src/api/` 已就绪）
- **并行性**：Wave 11（状态与路由治理层，供 P15 UI 消费）。
- **独占路径**：
  - `frontend/src/router/index.ts`
  - `frontend/src/App.vue`
  - `frontend/src/views/NotFoundView.vue`、`frontend/src/views/useConversationWorkspace.ts`、`frontend/src/views/index.ts`
  - `frontend/src/stores/**`
  - `frontend/src/composables/useConversationStreaming.ts`、`frontend/src/composables/index.ts`
  - `frontend/tests/ui/router.test.ts`、`frontend/tests/auth/session.test.ts`、`frontend/tests/ui/conversations-store.test.ts`、`frontend/tests/streaming/store.test.ts`、`frontend/tests/ui/workspace.test.ts`
- **禁止项**：不得将 `EventSource` 实例存入 Pinia `state`；不得保留 `skipNextOpenConversationId` 标志位；不得在 401/404 时让 SSE 无限 `reconnecting`；不得改动 `backend/**`。

## Global Constraints

- Route `/c/:conversationId([1-9][0-9]*)` rejects non-numeric IDs into catch-all `not-found` route (`SPEC.md` §9.6).
- `useSessionStore` drops duplicate aliases (`isReady`, `load`, `clear`), keeping canonical `isAuthenticated`, `bootstrap`, `markAnonymous` (`SPEC.md` §9.6).
- `useConversationStore` drops unread `error` state, exposes `acceptSubmitted(conversation)`, and `refresh()` uses `updateInPlace()` instead of `upsert()` (`SPEC.md` §9.6).
- `useTurnStore` tracks `messagesError` (with `retryHydrateTurnMessages`) and evicts least-recently-used inactive buckets beyond `MAX_CACHED_CONVERSATIONS = 10` (`SPEC.md` §9.6).
- `useConversationWorkspace` uses L2 Toast (`notifyError`) for one-shot actions, exposes `conversationNotFound` state for 404 `/c/:id`, and keeps `status` strictly for persistent connection states (`reconnecting` / `recovery`) (`SPEC.md` §9.3, §9.6).

## Review Focus

- `App.vue` bootstrap failure while sitting on `/login`: clicking retry and succeeding as `authenticated` must redirect away from `/login` to `sanitizeRedirect(route.query.redirect)`.
- Unauthenticated user visiting `/unknown/path` or `/c/abc`: router guard must redirect to `/login` (never bypass auth into a 404 page).
- SSE `onError` triggering single-flight probe: when `getTurn` returns 404 or terminal status (`completed`/`failed`), close stream and converge turn instead of staying stuck in `reconnecting`; when 401, `ApiClient` triggers `onUnauthorized`.
- `turns.buckets` LRU eviction must NEVER evict the currently active conversation or any conversation with a running turn.
- First message submission from draft (`/`) calling `router.replace("/c/:id")` without `skipNextOpenConversationId`: route watcher calls `openConversation(id)` which short-circuits idempotently without closing the live SSE stream.

---

### Task 1: Govern Pinia Stores (`session`, `conversations`, `turns`, `conversation-stream`)

**Files:**
- Modify: `frontend/src/stores/session.ts`
- Modify: `frontend/src/stores/conversations.ts`
- Modify: `frontend/src/stores/turns.ts`
- Modify: `frontend/src/stores/conversation-stream.ts`
- Test: `frontend/tests/auth/session.test.ts`、`frontend/tests/ui/conversations-store.test.ts`、`frontend/tests/streaming/store.test.ts`

**Interfaces:**
- Consumes: `resolveUserError` from `@/errors`, `ApiClient` / `ApiError` from `@/api`
- Produces:
  - `useSessionStore`: canonical `isAuthenticated`, `bootstrap`, `login`, `register`, `logout`, `markAnonymous`, `resetUnknown` (Chinese `error` via `resolveUserError`)
  - `useConversationStore`: no dead `error` field; adds `acceptSubmitted(conversation: ConversationResponse)`; `refresh()` calls `updateInPlace()`
  - `useTurnStore`: `messagesErrorForConversation(cid)`, `failedMessageTurnIdsForConversation(cid)`, `retryHydrateTurnMessages(cid, api?)`, LRU eviction (`MAX_CACHED_CONVERSATIONS = 10`)
  - `useConversationStreamStore`: no `subscription` in Pinia `state`; uses `conversations.acceptSubmitted()`; probes turn on SSE `onError` (single-flight) to settle 401/404/terminal turns

- [ ] **Step 1: Write failing store tests**

Update `session.test.ts`, `conversations-store.test.ts`, and `store.test.ts` to verify:
1. `session` error is translated to Chinese and canonical methods work without legacy aliases.
2. `conversations.refresh()` preserves list ordering (does not move an older conversation to top) and `acceptSubmitted()` sets `current` + `upsert`.
3. `turns` LRU evicts oldest inactive buckets beyond 10 while keeping active/running buckets; `hydrateTurnMessages` failure populates `messagesError` and `retryHydrateTurnMessages` recovers it.
4. `conversationStream.$state` contains no `subscription` key; SSE `onError` probes `getTurn` and settles/closes when terminal or 404 (and delegates 401 to `ApiClient`).

- [ ] **Step 2: Run store tests to verify failure**

Run: `pnpm --dir frontend test -- tests/auth/session.test.ts tests/ui/conversations-store.test.ts tests/streaming/store.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement Store governance updates**

Update `session.ts`, `conversations.ts`, `turns.ts`, and `conversation-stream.ts` per interfaces above.

- [ ] **Step 4: Run store tests to verify pass**

Run: `pnpm --dir frontend test -- tests/auth/session.test.ts tests/ui/conversations-store.test.ts tests/streaming/store.test.ts`
Expected: PASS.

---

### Task 2: Govern Router, `App.vue` Retry Closure & Workspace Orchestration

**Files:**
- Create: `frontend/src/views/NotFoundView.vue`
- Modify: `frontend/src/views/index.ts`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/App.vue`
- Modify: `frontend/src/composables/useConversationStreaming.ts`
- Modify: `frontend/src/views/useConversationWorkspace.ts`
- Modify: `frontend/src/views/ConversationWorkspaceView.vue`（适配移除 `skipNextOpenConversationId` / 统一路由同步与新的 `workspace` 接口；组件抽离留 P15）
- Test: `frontend/tests/ui/router.test.ts`、`frontend/tests/ui/workspace.test.ts`

**Interfaces:**
- Consumes: Task 1 stores, `@/errors` (`resolveUserError`, `notifyError`)
- Produces:
  - `appRoutes`: `/login`, `/register`, `/`, `/c/:conversationId([1-9][0-9]*)`, `/:pathMatch(.*)*` (`name: "not-found"`, `meta: { requiresAuth: true }`)
  - `ConversationWorkspace`: removes `actionError` (one-shot errors go to L2 Toast via `notifyError`), adds `conversationNotFound: ComputedRef<boolean>`, `messagesError: ComputedRef<string | null>`, `retryTurnMessages: () => Promise<void>`; `status` emits only `"reconnecting" | "recovery" | null`; unifies `route.params.conversationId` sync without `skipNextOpenConversationId` and removes redundant `session.load()`

- [ ] **Step 1: Write failing router & workspace tests**

Update `frontend/tests/ui/router.test.ts` and `frontend/tests/ui/workspace.test.ts` to verify:
1. Authenticated `/unknown` and `/c/abc` render `not-found` route; unauthenticated `/unknown` redirects to `/login`.
2. `App.vue` retry succeeding while on `/login` redirects to `/` (or `redirect` query).
3. Opening non-existent `/c/999` (404 `conversation_not_found`) sets `conversationNotFound = true` instead of showing draft empty state with locked composer.
4. One-shot action failures (rename, delete, loadMore, loadOlder, send) invoke Toast (`notifyError`) with Chinese text and do NOT set persistent Banner `status`.
5. Draft first message submission (`router.replace("/c/:id")`) keeps live SSE open via idempotent `openConversation` without `skipNextOpenConversationId`.

- [ ] **Step 2: Run router & workspace tests to verify failure**

Run: `pnpm --dir frontend test -- tests/ui/router.test.ts tests/ui/workspace.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement Router, `NotFoundView.vue`, `App.vue`, and unified workspace orchestration**

Implement changes in `router/index.ts`, `NotFoundView.vue`, `App.vue`, `useConversationStreaming.ts`, `useConversationWorkspace.ts`, and wire `ConversationWorkspaceView.vue` to the updated facade.

- [ ] **Step 4: Run typecheck and full frontend unit test suite**

Run: `pnpm --dir frontend typecheck && pnpm --dir frontend test`
Expected: PASS.
