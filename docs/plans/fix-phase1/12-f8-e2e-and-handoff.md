# fix-phase1 / Plan 12: F8 E2E, Static Bundle Rebuild & Handoff Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking. **Review cadence (user override):** Skip per-task reviews; run a consolidated review once the plan (or a critical milestone) is complete.

**Goal:** Update E2E test harness and Playwright specs to prove every F8 Turn-First requirement end-to-end against real PostgreSQL and Redis, rebuild the bundled SPA static assets, pass all 7 full-repo verification gates, and update `fix-phase1` specification and roadmap statuses to completed.

**Architecture:** Rebuild `backend/app/web/static` from the P11 frontend build via `./scripts/build-frontend.sh`, adapt `backend/tests/e2e_support/app.py` (if needed for multi-turn seeding or tool/failure scenarios), and run Playwright E2E against the real ASGI app + PostgreSQL + Redis verifying network request counts (single-request draft submit, `GET /turns` + 1 batch `GET /messages`, zero reload on `[DONE]`/`failed`, scroll-up pagination, inline errors, and `after=0-0` refresh replay).

**Tech Stack:** Playwright, Python 3.12, Uvicorn, PostgreSQL 16, Redis, Vite, pnpm, uv.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v2.0 §8.7 DoD)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P10 与 P11 均已完成
- **并行性**：Wave 9（最终验收波次）。
- **独占路径**：
  - `backend/tests/e2e_support/app.py`
  - `frontend/e2e/phase1-happy-path.spec.ts`、`frontend/e2e/fix-phase1-turns.spec.ts`
  - `backend/app/web/static/**`
  - `docs/specs/fix-phase1/SPEC.md`、`docs/plans/fix-phase1/00-overview.md`、`docs/plans/overview.md`
- **禁止项**：生产源码不得增加仅供测试使用的后门或分支；不得访问真实 LLM；必须以真实命令实测输出作为验收证据。

## Global Constraints

- Playwright E2E runs against real PostgreSQL + real Redis + scripted fake LLM (`AGENTS.md` §3).
- Static bundle in `backend/app/web/static` must be rebuilt via `./scripts/build-frontend.sh` before running E2E and final commit.
- All 7 repo gates (`ruff`, `mypy`, `pytest`, `frontend typecheck`, `frontend test`, `frontend build`, Playwright E2E) must pass with zero failures (`SPEC.md` §8.7).

## Review Focus

- E2E explicitly intercepts/observes network requests to prove:
  1. Draft page first message sends exactly 1 `POST /api/v1/conversations` (no empty conversation creation).
  2. Opening a conversation sends `GET /turns` followed by 1 batch `GET /messages?turn_id=...` (not N requests per turn), and expanding a collapsed tool card triggers **0** additional network requests.
  3. Completing (`[DONE]`) or failing (`agent.loop.failed`) a turn triggers **0** `GET /turns` or `GET /messages` reload requests.
  4. Opening a >20-turn conversation loads only the latest page first, then scrolling/clicking `"加载更早对话"` prepends older turns in chronological order without duplicates.
  5. Reloading the browser mid-stream replays from `GET /api/v1/conversations/{id}/turns/{turn_id}/events?after=0-0` with empty `sessionStorage` and finishes cleanly.

---

### Task 1: Rebuild Static SPA & Update Playwright E2E Suite for F8

**Files:**
- Modify: `backend/tests/e2e_support/app.py` (if helper seed route or scripted trigger needed for >20 turns / tool steps — keep strictly inside `backend/tests/e2e_support/`)
- Modify: `frontend/e2e/phase1-happy-path.spec.ts`
- Modify: `frontend/e2e/fix-phase1-turns.spec.ts`
- Rebuild: `backend/app/web/static/**`

**Interfaces:**
- Consumes: P10 backend HTTP/SSE + P11 frontend build
- Produces: Passing E2E coverage for all F8 DoD items and up-to-date `backend/app/web/static` bundle.

- [ ] **Step 1: Rebuild bundled frontend static assets**

Run: `./scripts/build-frontend.sh`
Expected: Succeeds and updates `backend/app/web/static`.

- [ ] **Step 2: Update Playwright E2E specs (`phase1-happy-path.spec.ts`, `fix-phase1-turns.spec.ts`)**

Cover all 5 Review Focus assertions plus:
- Unified `POST /api/v1/conversations` for both draft first turn and follow-up turns.
- Per-turn `[data-testid="turn-token-usage"]` present when usage returned, hidden when `null`; `[data-testid="conversation-token-usage"]` absent everywhere.
- Failed turn displays inline `[data-testid="turn-error"]` (`role="alert"`) under the failed turn card without a global failed banner, and subsequent turn succeeds cleanly.
- Long conversation (>20 turns seeded via E2E harness): initial page loads 20 latest turns + 1 batch `GET /messages?turn_id=...`, clicking/scrolling loads remaining earlier turns in order, and expanding a collapsed tool step makes 0 extra HTTP calls.
- Mid-stream browser reload recovers cleanly via `turns/{turn_id}/events?after=0-0` with zero `sessionStorage` streaming snapshots.

- [ ] **Step 3: Run full Playwright E2E suite against live E2E Uvicorn server**

Start `ALL_PROXY="" all_proxy="" uv run uvicorn backend.tests.e2e_support.app:create_e2e_app --factory --host 127.0.0.1 --port 8012`, then run:
```bash
ALL_PROXY="" all_proxy="" MERA_E2E_CHROME_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
```
Stop the E2E server daemon cleanly after verification.
Expected: All Playwright E2E specs PASS.

- [ ] **Step 4: Commit E2E & rebuilt static assets**

```bash
git add backend/tests/e2e_support/app.py frontend/e2e backend/app/web/static
git commit -m "test(e2e): verify F8 Turn-First flow, pagination, zero-reload, and rebuild static bundle"
```

---

### Task 2: Run All 7 Full-Repo Gates & Finalize Documentation Statuses

**Files:**
- Modify: `docs/specs/fix-phase1/SPEC.md`
- Modify: `docs/plans/fix-phase1/00-overview.md`
- Modify: `docs/plans/overview.md`

**Interfaces:**
- Consumes: Passing code and E2E from P08–P12 Task 1
- Produces: Verified full-repo gate outputs recorded in `00-overview.md` and completed statuses in `SPEC.md` and `docs/plans/overview.md`.

- [ ] **Step 1: Run all 6 non-E2E full-repo gates on final tree**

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

- [ ] **Step 2: Update status & verification handoff in `SPEC.md`, `00-overview.md`, and `docs/plans/overview.md`**

Mark `fix-phase1` v2.0 (F8 / P08–P12) as `Implemented` / `Completed` with actual date and exact command outputs.

- [ ] **Step 3: Commit final documentation handoff**

```bash
git add docs/specs/fix-phase1/SPEC.md docs/plans/fix-phase1/00-overview.md docs/plans/overview.md
git commit -m "docs(plans): mark fix-phase1 v2.0 F8 Turn-First refactor completed"
```

---

## Verification & Handoff

- All 7 full-repo verification gates pass on the final tree (`ruff`, `mypy`, `pytest`, `frontend typecheck`, `frontend test`, `frontend build` + `./scripts/build-frontend.sh`, Playwright E2E).
- Ready for final whole-branch review and branch integration (`finishing-a-development-branch`).
