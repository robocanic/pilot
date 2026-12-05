# fix-phase1 / Plan 16: F9 Static Bundle Rebuild, Playwright E2E, Consolidated Review & Handoff Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Consolidated review across P13–P15 prior to final sign-off.

**Goal:** Rebuild the production static SPA bundle, extend Playwright E2E tests to prove F9 error presentation and routing behaviors end-to-end against real PostgreSQL and Redis, run a consolidated code review + all 7 repo verification gates, and update `fix-phase1` specification and roadmap statuses to completed.

**Architecture:** Build `backend/app/web/static` via `./scripts/build-frontend.sh`, run Playwright E2E against the live Uvicorn E2E app (`backend.tests.e2e_support.app:create_e2e_app`), verify both new F9 scenarios (404 conversation recovery page, Chinese error copy with zero raw English, single-channel Toast on send failure with draft preserved, auth form client-side validation blocking) and all existing Phase 1 / 1.1 / F8 regressions.

**Tech Stack:** Playwright, Vite, pnpm, Python 3.12, Uvicorn, PostgreSQL 16, Redis, uv.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v3.0 §9.7 DoD)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`completed`
- **前置**：P13、P14、P15 均已完成
- **并行性**：Wave 13（最终验收波次）。
- **独占路径**：
  - `frontend/e2e/**`
  - `backend/app/web/static/**`
  - `docs/specs/fix-phase1/SPEC.md`、`docs/plans/fix-phase1/00-overview.md`、`docs/plans/overview.md`
- **禁止项**：生产源码不得增加仅供测试使用的后门；不得访问真实 LLM；所有门禁结果必须来自真实命令执行输出。

## Global Constraints

- Static bundle in `backend/app/web/static` must be rebuilt via `./scripts/build-frontend.sh` before E2E (`SPEC.md` §9.7).
- All 7 repo gates (`ruff`, `mypy`, `pytest`, `frontend typecheck`, `frontend test`, `frontend build`, Playwright E2E) must pass with zero errors (`SPEC.md` §9.7).

## Review Focus

- Visiting `/c/999999` renders Chinese 404 state ("该对话不存在或已被删除") with "开始新对话" button (not empty welcome stage with locked composer, and no raw English `"Conversation not found."`).
- Visiting `/c/abc` or `/unknown-route` renders Chinese 404 page when authenticated, and redirects to `/login` when unauthenticated.
- Submitting empty login form displays inline Chinese validation hints and sends 0 `POST /api/v1/auth/login` requests.
- Existing E2E tests (`phase1-happy-path.spec.ts`, `phase1-5-auth.spec.ts`, `fix-phase1-turns.spec.ts`) remain green with updated Chinese turn error assertions where applicable.

---

### Task 1: Rebuild Static SPA & Extend Playwright E2E Suite for F9

**Files:**
- Modify: `frontend/e2e/phase1-5-auth.spec.ts`
- Modify: `frontend/e2e/fix-phase1-turns.spec.ts`
- Rebuild: `backend/app/web/static/**`

**Interfaces:**
- Consumes: P13–P15 frontend build & existing E2E backend harness
- Produces: Passing E2E coverage for F9 DoD + updated `backend/app/web/static`

- [ ] **Step 1: Rebuild bundled frontend static assets**

Run: `./scripts/build-frontend.sh`
Expected: Succeeds and updates `backend/app/web/static`.

- [ ] **Step 2: Add F9 Playwright E2E scenarios**

Cover:
1. Authenticated navigation to non-existent `/c/999999` shows Chinese 404 conversation state (no English `"Conversation not found."`) and clicking "开始新对话" returns to `/` with enabled composer.
2. Authenticated navigation to `/c/abc` or `/not-a-route` shows 404 page; unauthenticated navigation to `/not-a-route` redirects to `/login`.
3. Submitting empty login form shows inline validation errors and makes 0 login HTTP requests.
4. Failed turn displays Chinese inline turn error (`[data-testid="turn-error"]`) without raw English backend error copy.

- [ ] **Step 3: Run full Playwright E2E suite against live Uvicorn E2E server**

Run Uvicorn E2E app (`backend.tests.e2e_support.app:create_e2e_app --factory --host 127.0.0.1 --port 8012`) and execute:
```bash
ALL_PROXY="" all_proxy="" MERA_E2E_CHROME_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
```
Stop the E2E server daemon cleanly after verification.
Expected: All Playwright E2E specs PASS.

---

### Task 2: Consolidated Review, Full 7-Gate Verification & Documentation Handoff

**Files:**
- Modify: `docs/specs/fix-phase1/SPEC.md`
- Modify: `docs/plans/fix-phase1/00-overview.md`
- Modify: `docs/plans/overview.md`

- [ ] **Step 1: Perform consolidated review of P13–P15 diff against `SPEC.md` §9 and `AGENTS.md` §4**

Verify zero `any`/`as any`, zero raw `error.message` UI rendering, zero leaked listeners/timers, clean TypeScript strictness, and full spec coverage. Fix any issues found before final gates.

- [ ] **Step 2: Run all 6 non-E2E full-repo gates**

Run:
```bash
uv run ruff check backend
uv run mypy backend/app
ALL_PROXY="" all_proxy="" uv run pytest -q
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```
Expected: All 6 commands pass with 0 errors/failures.

- [ ] **Step 3: Update handoff statuses in `SPEC.md`, `00-overview.md`, and `docs/plans/overview.md`**

Mark `fix-phase1` v3.0 (F9 / P13–P16) as `Implemented` / `Completed` with actual verification command outputs.
