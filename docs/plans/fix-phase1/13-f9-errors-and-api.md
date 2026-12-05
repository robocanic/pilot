# fix-phase1 / Plan 13: F9 Error Catalog, Toast Service & HTTP/SSE Hardening Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Establish a single Chinese user-facing error translation catalog and lightweight Toast notification service, harden the unified HTTP/SSE transport (default timeout, abort vs timeout vs network distinction, `#requestVoid`, 403 `csrf_failed` single-retry recovery, domain-split API modules), and move auth lifecycle wiring out of `createAppRouter()` into `main.ts`.

**Architecture:** Introduce `frontend/src/errors/` (`catalog.ts`, `toast.ts`, `index.ts`) as the single error-to-copy and transient notification layer. Split `frontend/src/api/http.ts` into a core transport/request engine (`client.ts`) plus domain modules (`auth.ts`, `conversations.ts`, `turns.ts`), preserving the `ApiClient` facade export for seamless consumption and testability. Explicitly wire `installAuthLifecycle(router)` in `main.ts`.

**Tech Stack:** Vue 3, TypeScript strict (`noUncheckedIndexedAccess`), Element Plus (`ElMessage`), Vitest.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v3.0 §9.3, §9.4)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`completed`
- **前置**：P12 已完成（v2.0 F8 全部通过）
- **并行性**：Wave 10（F9 基础设施层，为 P14 与 P15 提供错误翻译、Toast 服务与加固后的 API 内核）。
- **独占路径**：
  - `frontend/src/errors/**`
  - `frontend/src/api/**`
  - `frontend/src/main.ts`
  - `frontend/src/router/index.ts`（仅移除隐式 `installAuthLifecycle(router)` 副作用；路由定义改动在 P14）
  - `frontend/tests/errors/**`、`frontend/tests/streaming/contracts.test.ts`、`frontend/tests/streaming/http.test.ts`、`frontend/tests/auth/lifecycle.test.ts`
- **禁止项**：禁止 `any` / `as any`；禁止向 UI 裸出后端英文 `error.message`；禁止在生产源码中写测试后门；不得改动 `backend/**`。

## Global Constraints

- TypeScript `strict` and `noUncheckedIndexedAccess` stay enabled (`AGENTS.md` §4).
- Never display raw backend `error.message` or browser exception text directly to users (`SPEC.md` §9.3).
- `request_aborted` errors represent intentional cancellation and are silent by default (`SPEC.md` §9.3, §9.4).
- `BrowserHttpTransport` defaults to `15_000ms` timeout and composes external `AbortSignal` without leaking timers (`SPEC.md` §9.4).
- Protected mutating requests encountering `403 csrf_failed` refresh CSRF token once via single-flight bootstrap hook and retry once at most (`SPEC.md` §9.4).

## Review Focus

- Request timeout firing vs caller-triggered `AbortController.abort()`: timeout must throw `ApiError(0, "request_timeout", ...)` while caller abort throws `ApiError(0, "request_aborted", ...)` and clears timers in `finally`.
- `403 csrf_failed` retry loop guard: if the single retry also returns `403 csrf_failed`, throw `ApiError` without infinite recursion; if CSRF refresh returns `401`, trigger `onUnauthorized`.
- Unknown backend error code or non-`Error` thrown value: `resolveUserError` must always return a clean Chinese contextual fallback message, never raw English text.
- Duplicate rapid Toast calls with identical message: deduplicate/throttle gracefully without stacking noisy identical toasts.
- `mapHttpError` failing to parse malformed non-JSON HTTP error bodies preserves the parse error in `ApiError.originalCause`.

---

### Task 1: Build Unified Error Translation Catalog & Toast Service

**Files:**
- Create: `frontend/src/errors/catalog.ts`
- Create: `frontend/src/errors/toast.ts`
- Create: `frontend/src/errors/index.ts`
- Test: `frontend/tests/errors/catalog.test.ts`
- Test: `frontend/tests/errors/toast.test.ts`

**Interfaces:**
- Consumes: `ApiError` from `@/api`, `ConversationError` from `@/types`
- Produces:
  - `ErrorSeverity = "error" | "warning" | "info"`
  - `ErrorContext = "generic" | "bootstrap" | "login" | "register" | "logout" | "conversation_open" | "conversation_list" | "conversation_rename" | "conversation_delete" | "turn_send" | "turn_load" | "turn_messages" | "turn_execution" | "tool_execution" | "stream" | "copy"`
  - `UserFacingError = Readonly<{ code: string; message: string; severity: ErrorSeverity; retryable: boolean; requestId: string | null }>`
  - `resolveUserError(error: unknown, context?: ErrorContext): UserFacingError`
  - `resolveCodeError(code: string, context?: ErrorContext, requestId?: string | null): UserFacingError`
  - `isSilentError(error: unknown): boolean`
  - `ToastSink = (options: Readonly<{ message: string; type: ErrorSeverity; duration: number; showClose: boolean }>) => void`
  - `notifyToast(message: string, severity?: ErrorSeverity): void`
  - `notifyError(error: unknown, context?: ErrorContext): UserFacingError | null`
  - `configureToastSink(sink: ToastSink | null): void`

- [ ] **Step 1: Write failing tests for error catalog & toast deduplication**

Create `frontend/tests/errors/catalog.test.ts` asserting every frozen HTTP/Auth/Conversation/Turn/Agent/Tool/Transport error code maps to Chinese copy (no raw English leakage), unknown codes use contextual Chinese fallback, `request_aborted` is marked silent, and `requestId` is preserved. Create `frontend/tests/errors/toast.test.ts` asserting `notifyError` suppresses `request_aborted`, emits Chinese toast for real errors, and deduplicates identical rapid messages.

- [ ] **Step 2: Run tests to verify failure**

Run: `pnpm --dir frontend test -- tests/errors`
Expected: FAIL (modules do not exist yet).

- [ ] **Step 3: Implement `catalog.ts`, `toast.ts`, and `index.ts`**

Implement full `ERROR_CATALOG`, `CONTEXT_FALLBACKS`, `resolveUserError`, `resolveCodeError`, `isSilentError`, and thin `ElMessage`-backed `toast.ts` with clean sink injection and deduplication window.

- [ ] **Step 4: Run tests to verify pass**

Run: `pnpm --dir frontend test -- tests/errors`
Expected: PASS.

---

### Task 2: Harden & Modularize HTTP Client (`client.ts` + Domain Modules) & Explicit Lifecycle Wiring

**Files:**
- Create: `frontend/src/api/client.ts`
- Create: `frontend/src/api/auth.ts`
- Create: `frontend/src/api/conversations.ts`
- Create: `frontend/src/api/turns.ts`
- Modify: `frontend/src/api/http.ts`
- Modify: `frontend/src/api/index.ts`
- Modify: `frontend/src/composables/useAuthLifecycle.ts`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/main.ts`
- Test: `frontend/tests/streaming/http.test.ts`、`frontend/tests/auth/lifecycle.test.ts`

**Interfaces:**
- Consumes: `@/types` parsers
- Produces:
  - `DEFAULT_HTTP_TIMEOUT_MS = 15_000`
  - `HttpRequest` (adds optional `timeoutMs?: number`)
  - `ApiClientAuthContext` (adds optional `refreshCsrfToken?: () => Promise<string | null>`)
  - `HttpClientCore` in `client.ts` with `requestJson(...)` and `requestVoid(...)`
  - Domain builders `createAuthApi`, `createConversationsApi`, `createTurnsApi`
  - `ApiClient` facade in `http.ts` composing all domain methods with backwards-compatible signatures
  - `createAppRouter` no longer calls `installAuthLifecycle` implicitly; `main.ts` invokes `installAuthLifecycle(router)` explicitly

- [ ] **Step 1: Write failing tests for timeout, abort, `#requestVoid`, `403 csrf_failed` recovery, `mapHttpError` cause, and explicit lifecycle**

Create `frontend/tests/streaming/http.test.ts` covering:
1. `BrowserHttpTransport` timeout fires `request_timeout` and caller `AbortController.abort()` fires `request_aborted`.
2. `logout` and `deleteConversation` both go through `requestVoid` expecting 204 and throwing `ApiError` on non-204.
3. Protected `POST`/`PATCH`/`DELETE` returning `403 csrf_failed` invokes `refreshCsrfToken` once, retries with new `X-CSRF-Token`, and does NOT loop on a second 403.
4. Malformed non-JSON error body populates `ApiError.originalCause`.
Update `frontend/tests/auth/lifecycle.test.ts` and `frontend/tests/ui/router.test.ts` if they depended on implicit `installAuthLifecycle` inside `createAppRouter`.

- [ ] **Step 2: Run targeted tests to verify failure**

Run: `pnpm --dir frontend test -- tests/streaming/http.test.ts tests/auth/lifecycle.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement modular `src/api/` and move `installAuthLifecycle` to `main.ts`**

Extract `client.ts` (`BaseHttpTransport`, `BrowserHttpTransport` with timeout + signal composition, `ApiError`, `HttpClientCore` with `requestJson` / `requestVoid` / `csrf_failed` single-retry / `mapHttpError` preserving cause), create `auth.ts`, `conversations.ts`, `turns.ts`, keep `ApiClient` & `apiClient` facade in `http.ts`, wire `refreshCsrfToken` in `useAuthLifecycle.ts`, and move `installAuthLifecycle(router)` from `router/index.ts` to `main.ts`.

- [ ] **Step 4: Run targeted tests and typecheck**

Run: `pnpm --dir frontend typecheck && pnpm --dir frontend test`
Expected: PASS.
