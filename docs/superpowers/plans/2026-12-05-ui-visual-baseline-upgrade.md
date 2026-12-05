# 麦芽（Mera） Frontend Global Visual Baseline Upgrade Plan

**Goal:** Apply the approved `DESIGN.md` ("The Quiet Commerce Workbench" — Codex/ChatGPT/Linear monochrome neutral shell + Merchant Coral `#ce411f` branded primary CTAs + full Light & Dark semantic token system) across 麦芽（Mera）'s Vue 3 frontend without breaking any Phase 1 / 1.1 / 1.2 contracts or tests.

**Architecture:** All visual constants live in `frontend/src/styles/tokens.css` (Light `:root` + Dark `[data-theme="dark"]`) bridged to Element Plus / Element-Plus-X theme variables. A small, strictly-typed `useTheme` composable manages light/dark switching, `localStorage` persistence, system preference fallback, and DOM synchronization (`data-theme` + `.dark`). Component templates receive minimal semantic/icon refinements (authored SVGs replacing unicode glyphs, brand emblem lockup, theme toggle control) while preserving all existing `data-testid`, ARIA contracts, props, and emits.

**Tech Stack:** Vue 3, TypeScript strict, Pinia, Element Plus, Element-Plus-X, Vitest, Vite.

**Spec:** [DESIGN.md](../../../DESIGN.md), [PRODUCT.md](../../../PRODUCT.md)

## Global Constraints

- Zero raw color values in business components or `global.css`; every color routes through `tokens.css`.
- WCAG AA contrast verified mathematically: body/button text ≥ 4.5:1 (`#ce411f` + `#ffffff` = 4.77:1; light muted ≥ 5.0:1; dark muted ≥ 5.39:1), controls & focus rings ≥ 3:1.
- Never convey state by color alone; retain text/icon cues for `idle` / `running` / `failed` / `reconnecting`.
- Respect `prefers-reduced-motion: reduce`; zero new dependencies; strict TypeScript (`no any`, `noUncheckedIndexedAccess`).
- Preserve all existing Phase 1 / 1.1 / 1.2 UI tests, `data-testid`, ARIA labels, and `<Bubble max-width="min(50rem, 100%)">`.

## Review Focus

1. SSR / non-browser test environments (`renderToString`, Vitest node runtime) must never throw when `window`, `document`, or `localStorage` is absent.
2. Corrupted or unexpected values in `localStorage` (`mera-theme`) must safely fall back to system preference / `light`.
3. Element Plus popovers, dropdown menus, and mobile `ElDrawer` must inherit dark mode tokens cleanly (no white-on-white or dark-on-light contrast breaks).
4. Long streaming Markdown (tables, fenced code blocks, long URLs) must remain readable with `tabular-nums` and zero horizontal overflow on desktop and mobile (`375px`).
5. Keyboard focus rings (`:focus-visible`) and `XSender` composer `:focus-within` must remain clearly visible in both Light and Dark modes.

---

### Task 1: Dual-Theme Composable (`useTheme`) & Semantic Token Foundation

**Files:**
- Create: `frontend/src/composables/useTheme.ts`
- Modify: `frontend/src/composables/index.ts`
- Modify: `frontend/src/styles/tokens.css`
- Modify: `frontend/src/main.ts`
- Test: `frontend/tests/ui/theme.test.ts`

**Verification:**
- `pnpm --dir frontend test tests/ui/theme.test.ts`
- `pnpm --dir frontend typecheck`

### Task 2: Global Stylesheet & Workspace Shell / Sidebar / Message Stream / Tool Trace / Composer

**Files:**
- Modify: `frontend/src/styles/global.css`
- Modify: `frontend/src/components/AppShell.vue` (theme toggle button, crisp SVG mobile menu icon)
- Modify: `frontend/src/components/AppConversationSidebar.vue` (麦芽（Mera） emblem lockup, crisp SVG plus icon, secondary full-width New Chat styling)
- Modify: `frontend/src/components/AppConversationItem.vue` (clean running dot + accessible status label)
- Modify: `frontend/src/components/AppMessageList.vue` (calm commerce-aligned empty state without eyebrow kicker)
- Modify: `frontend/src/components/AppToolStepGroup.vue` (authored SVG status & chevron icons, Codex compact trace look)
- Modify: `frontend/src/components/AppToolCallCard.vue` (authored SVG icon, refined monospace details)
- Modify: `frontend/src/views/ConversationWorkspaceView.vue` (status pill semantic classes & dot)

**Verification:**
- `pnpm --dir frontend typecheck`
- `pnpm --dir frontend test`

### Task 3: Auth Layout, Forms, Bootstrap Page & Theme Toggle Polish

**Files:**
- Modify: `frontend/src/components/AppAuthLayout.vue` (麦芽（Mera） emblem lockup + subtle top-right theme toggle)
- Modify: `frontend/src/App.vue` (refined connecting/error card with 麦芽（Mera） emblem)
- Modify: `frontend/src/styles/global.css` (auth card, focus states, dark mode Element Plus popper/drawer coverage)
- Test: `frontend/tests/ui/rendering.test.ts` (add assertions for theme toggle button & brand emblem rendering without breaking existing tests)

**Verification:**
- `pnpm --dir frontend typecheck`
- `pnpm --dir frontend test`
- `pnpm --dir frontend build`

### Task 4: Visual & Detector Verification

- Start Vite dev server (or preview build) and verify rendered Light & Dark modes across desktop (`1440×900`) and mobile (`390×844`) viewports, plus `impeccable detect` scan on `frontend/src` and rendered URL.
- Review git diff and commit clean atomic commits on `feature/ui-beautify`.
