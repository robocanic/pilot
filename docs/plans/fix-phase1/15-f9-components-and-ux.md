# fix-phase1 / Plan 15: F9 UI Error Spec, Reusable Components & Streaming Performance Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Deliver the full L1–L5 error presentation UI (independent `AppShell` `#banner` slot, Chinese inline/page states, single-channel send failure, local step-message retry), extract reusable UI primitives (`AppThemeToggle`, `AppAccountMenu`, `AppModal`/`AppConfirmDialog`/`AppShortcutsDialog`, `AppPasswordInput`, `AppBrandLockup`, `AppEmptyStage`, `useMessageListScroll`), fix the `O(N)` streaming watch in `AppMessageList`, fix auth form validation submit blocking, and prune dead component branches.

**Architecture:** Decompose `AppShell.vue` and `AppMessageList.vue` into focused single-responsibility components and composables while preserving existing semantic tokens and accessibility attributes. Wire every view and entity error display through `resolveUserError` / `notifyError`. Keep `AppStatusBanner` strictly mounted in `AppShell`'s `#banner` slot above `.app-shell__content` so centered empty stages never push persistent banners to mid-screen.

**Tech Stack:** Vue 3 (`<script setup lang="ts">`), TypeScript strict, Element Plus (`ElDropdown`, `ElDrawer`), Lucide icons, Vitest.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v3.0 §9.3, §9.5)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`completed`
- **前置**：P14 已完成（Store、Router 与 Workspace 编排已收口）
- **并行性**：Wave 12（组件重构与 UI 错误展示收口）。
- **独占路径**：
  - `frontend/src/components/**`
  - `frontend/src/composables/useMessageListScroll.ts`、`frontend/src/composables/index.ts`
  - `frontend/src/views/ConversationWorkspaceView.vue`、`frontend/src/views/LoginView.vue`、`frontend/src/views/RegisterView.vue`
  - `frontend/src/styles/global.css`
  - `frontend/tests/ui/**`
- **禁止项**：禁止裸颜色值；禁止绕过 DOMPurify 渲染 HTML；禁止发送失败双报；禁止 `AppMessageList` `watch` 拼接全量历史正文；不得改动 `backend/**`。

## Global Constraints

- `AppShell` provides dedicated `#banner` slot between `.app-shell__header` and `.app-shell__content`; `.app-shell--empty-stage` centering applies only to content/composer, never banners (`SPEC.md` §9.3).
- `AppStatusBanner` supports only `"reconnecting" | "recovery"` (removes dead `"running"` / `"failed"` / `"error"` display usages in workspace) (`SPEC.md` §9.3, §9.5).
- Sending failure surfaces once via L2 Toast (preserving draft); `AppChatComposer` keeps L1 validation only for local empty/maxLength checks (`SPEC.md` §9.3).
- `AppLoginForm` and `AppRegisterForm` block `emit("submit")` when client-side validation fails (`SPEC.md` §9.5).
- `AppMessageList` streaming auto-scroll watch runs in `O(1)` per token without joining historical message bodies (`SPEC.md` §9.5).

## Review Focus

- Empty-stage + `reconnecting` / `recovery` banner: banner stays pinned immediately below header, never floating in the vertical middle of the viewport.
- Modal accessibility (`AppModal`): Tab/Shift+Tab stays trapped inside modal, background scroll is locked while open, Escape closes (unless busy), and focus returns to previously focused element on close.
- Auth forms client validation: submitting empty or malformed email/short password shows field errors and emits 0 `submit` events; submitting valid values emits normalized payload.
- 404 conversation page inside workspace: shows clear Chinese state ("该对话不存在或已被删除") with "开始新对话" CTA and hides misleading draft welcome hero & composer.
- `AppAgentLoop` / `AppToolCallCard` errors: English backend error codes render Chinese user-facing messages via `resolveCodeError`; copy failure triggers Chinese Toast instead of silent swallow.

---

### Task 1: Extract Shared Primitives (`AppThemeToggle`, `AppBrandLockup`, `AppAccountMenu`, `AppModal`, `AppConfirmDialog`, `AppShortcutsDialog`) & Update `AppShell`

**Files:**
- Create: `frontend/src/components/AppThemeToggle.vue`
- Create: `frontend/src/components/AppBrandLockup.vue`
- Create: `frontend/src/components/AppAccountMenu.vue`
- Create: `frontend/src/components/AppModal.vue`
- Create: `frontend/src/components/AppConfirmDialog.vue`
- Create: `frontend/src/components/AppShortcutsDialog.vue`
- Modify: `frontend/src/components/AppShell.vue`
- Modify: `frontend/src/components/AppAuthLayout.vue`
- Modify: `frontend/src/components/AppConversationSidebar.vue`
- Modify: `frontend/src/App.vue`
- Modify: `frontend/src/components/index.ts`
- Modify: `frontend/src/styles/global.css`
- Test: `frontend/tests/ui/component-interactions.test.ts`、`frontend/tests/ui/rendering.test.ts`、`frontend/tests/ui/auth-logout.test.ts`

**Interfaces:**
- Consumes: `useTheme` from `@/composables`, `AppBrandMark`
- Produces:
  - `AppThemeToggle`: props `{ size?: number }`
  - `AppBrandLockup`: props `{ size?: BrandMarkSize; mood?: BrandMarkMood; interactive?: boolean; headingTag?: "h1" | "span" }`
  - `AppAccountMenu`: props `{ displayName: string | null; logoutLoading: boolean; showShortcuts?: boolean }`, emits `logout`, `open-shortcuts`
  - `AppModal`: props `{ open: boolean; titleId: string; role?: "dialog" | "alertdialog"; danger?: boolean; closeDisabled?: boolean }`, emits `close`
  - `AppConfirmDialog`: props `{ open: boolean; title: string; confirmLabel: string; loadingLabel?: string; loading?: boolean; danger?: boolean }`, emits `cancel`, `confirm`
  - `AppShortcutsDialog`: props `{ open: boolean }`, emits `close`
  - `AppShell`: adds `#banner` slot above `.app-shell__content`, removes shortcuts dialog business state and `logoutError` prop (logout errors go to Toast)

- [ ] **Step 1: Write/update component tests for `#banner` slot, `AppAccountMenu`, `AppModal` focus trap & Escape, and `AppThemeToggle`**

Add assertions in `frontend/tests/ui/component-interactions.test.ts` and `frontend/tests/ui/rendering.test.ts`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pnpm --dir frontend test -- tests/ui/component-interactions.test.ts tests/ui/rendering.test.ts tests/ui/auth-logout.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement extracted primitives and refactor `AppShell`, `AppAuthLayout`, `AppConversationSidebar`, `App.vue`**

Create the 6 shared components, update `AppShell.vue` to add `#banner` slot and delegate sidebar footer to `AppAccountMenu` + `AppThemeToggle`, move `AppShortcutsDialog` ownership to `ConversationWorkspaceView`, and update CSS for `#banner` outside `.app-shell__content`.

- [ ] **Step 4: Run tests to verify pass**

Run: `pnpm --dir frontend test -- tests/ui/component-interactions.test.ts tests/ui/rendering.test.ts tests/ui/auth-logout.test.ts`
Expected: PASS.

---

### Task 2: Extract Auth Form Primitives (`AppPasswordInput`, `auth-validation.ts`) & Unify Login/Register Error Mapping

**Files:**
- Create: `frontend/src/components/AppPasswordInput.vue`
- Create: `frontend/src/components/auth-validation.ts`
- Modify: `frontend/src/components/AppLoginForm.vue`
- Modify: `frontend/src/components/AppRegisterForm.vue`
- Modify: `frontend/src/views/LoginView.vue`
- Modify: `frontend/src/views/RegisterView.vue`
- Modify: `frontend/src/components/index.ts`
- Test: `frontend/tests/ui/auth-forms.test.ts`

**Interfaces:**
- Consumes: `resolveUserError` from `@/errors`
- Produces:
  - `validateDisplayName(value: string): string | null`
  - `validateEmail(value: string): string | null`
  - `validatePassword(value: string): string | null`
  - `AppPasswordInput`: `v-model: string`, props `{ id?: string; name?: string; autocomplete: string; placeholder: string; disabled: boolean; invalid: boolean; describedBy?: string }`

- [ ] **Step 1: Write failing auth form validation-blocking & error translation tests**

Update `frontend/tests/ui/auth-forms.test.ts` to assert submitting invalid/empty email or <8 char password shows inline errors and does NOT emit `submit`; valid inputs emit normalized payload.

- [ ] **Step 2: Run tests to verify failure**

Run: `pnpm --dir frontend test -- tests/ui/auth-forms.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement `AppPasswordInput`, `auth-validation.ts`, and refactor auth forms & views**

Refactor `AppLoginForm.vue` and `AppRegisterForm.vue` to reuse `AppPasswordInput` and block invalid submit; replace local `describeLoginError`/`describeRegistrationError` in `LoginView.vue` & `RegisterView.vue` with `resolveUserError(cause, "login" | "register")`.

- [ ] **Step 4: Run tests to verify pass**

Run: `pnpm --dir frontend test -- tests/ui/auth-forms.test.ts`
Expected: PASS.

---

### Task 3: Split `AppMessageList`, Fix `O(N)` Watch, Eliminate Double Send Error & Complete Workspace Error UI

**Files:**
- Create: `frontend/src/components/AppEmptyStage.vue`
- Create: `frontend/src/composables/useMessageListScroll.ts`
- Modify: `frontend/src/composables/index.ts`
- Modify: `frontend/src/components/AppMessageList.vue`
- Modify: `frontend/src/components/AppMessageBubble.vue`
- Modify: `frontend/src/components/AppAgentLoop.vue`
- Modify: `frontend/src/components/AppToolCallCard.vue`
- Modify: `frontend/src/components/AppStatusBanner.vue`
- Modify: `frontend/src/components/AppChatComposer.vue`
- Modify: `frontend/src/components/composer.ts`
- Modify: `frontend/src/components/index.ts`
- Modify: `frontend/src/views/ConversationWorkspaceView.vue`
- Modify: `frontend/src/styles/global.css`
- Test: `frontend/tests/ui/composer.test.ts`、`frontend/tests/ui/rendering.test.ts`、`frontend/tests/ui/component-interactions.test.ts`、`frontend/tests/ui/workspace.test.ts`

**Interfaces:**
- Consumes: `resolveCodeError` / `notifyError` from `@/errors`, P14 `useConversationWorkspace`, Task 1 primitives
- Produces:
  - `AppEmptyStage`: props `{ displayName: string | null }`, emits `quick-prompt`
  - `useMessageListScroll`: composable handling `followsLatest`, `showScrollToBottom`, `IntersectionObserver`, scroll-anchor preservation on prepend, and `O(1)` tail-change reactivity
  - `AppStatusBanner`: `kind: "reconnecting" | "recovery"` only
  - `composer.ts`: local L1 validation only; on `onSend` rejection returns `{ clearDraft: false, error: null }` (letting L2 Toast own server/network error feedback)
  - `ConversationWorkspaceView`: renders persistent `AppStatusBanner` in `#banner` slot, renders L5 404 state card when `workspace.conversationNotFound.value`, renders L4 local step-message retry bar when `workspace.messagesError.value`, owns `AppConfirmDialog` & `AppShortcutsDialog`

- [ ] **Step 1: Write failing tests for single-channel send failure, Chinese entity errors, 404 workspace UI, `#banner` placement, and `useMessageListScroll`**

Update `composer.test.ts`, `rendering.test.ts`, `component-interactions.test.ts`, and `workspace.test.ts`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pnpm --dir frontend test -- tests/ui/`
Expected: FAIL.

- [ ] **Step 3: Implement `AppEmptyStage`, `useMessageListScroll`, component cleanups, and `ConversationWorkspaceView` updates**

Implement all files listed above, ensuring `AppAgentLoop` & `AppToolCallCard` translate error codes to Chinese via `resolveCodeError` and report clipboard copy failure via `notifyError`, and `AppMessageBubble` prunes dead assistant/streaming branches.

- [ ] **Step 4: Run full frontend typecheck, unit tests & build**

Run: `pnpm --dir frontend typecheck && pnpm --dir frontend test && pnpm --dir frontend build`
Expected: PASS with 0 errors.
