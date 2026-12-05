# fix-phase1 / Plan 07: End-to-End Verification, SPA Sync & Status Handoff Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove every `fix-phase1` Definition of Done item end-to-end across real PostgreSQL, real Redis, FastAPI, and Vue SPA via Playwright E2E, synchronize the embedded SPA bundle if needed, and update `SPEC.md`, `00-overview.md`, and `docs/plans/overview.md` to completed status.

**Architecture:** Extend the existing `backend/tests/e2e_support/` scripted model harness to emit deterministic multi-step `usage_metadata` and controlled `STREAM_RESET` / failure scenarios without adding any test-only branches to production source code. Run all 7 full-repo verification gates before flipping any document status to completed.

**Tech Stack:** Playwright, FastAPI, PostgreSQL 16+, Redis Streams, Vite/pnpm, uv/pytest/Ruff/mypy.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0, §6)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P05（后端完整装配与回归）与 P06（前端流恢复与 Token UI）均完成并交接。
- **并行性**：不可并行；Wave 5 最终验收门禁。
- **独占路径**：
  - `frontend/e2e/**`
  - `backend/tests/e2e_support/**`
  - `backend/app/web/static/**`（仅 SPA 构建同步）
  - `docs/specs/fix-phase1/SPEC.md`、`docs/plans/fix-phase1/00-overview.md`、`docs/plans/overview.md`
- **禁止项**：禁止在任意验证门禁失败或跳过时将文档标记为完成；禁止在 E2E 中访问真实外部 LLM 或使用固定时长 `sleep`；禁止修改生产源码加测试后门。

## Global Constraints

- All 7 repo verification commands must execute and pass against real PostgreSQL and real Redis (`AGENTS.md` §3–4, `SPEC.md` §6).
- All E2E synchronization must use explicit DOM role/state assertions or server-side barriers, never `waitForTimeout` / `sleep`.

## Review Focus

- Back-to-back multi-turn conversation in real browser (Turn 1 finishes → user immediately sends Turn 2): zero `STREAM_RESET` banner, zero HTTP 503, both turns persisted and displayed in order.
- Page reload mid-history: per-turn token usage and conversation cumulative token usage remain identical before and after `page.reload()`.
- Turn 1 fails with an error → composer unlocks → user sends Turn 2 which succeeds: both UI recovery and DB retention of Turn 1's failed record verified.
- Null-usage turn (simulating `custom` profile with `stream_usage=False`): UI displays reply cleanly without rendering `"0 tokens"`.
- Fresh Alembic migration head check in E2E startup confirming zero physical foreign keys (`pg_constraint.contype = 'f'` == 0).

---

### Task 1: Extend E2E Scripted Model Harness & Add Playwright `fix-phase1` Specs

**Files:**
- Modify: `backend/tests/e2e_support/app.py`
- Create: `frontend/e2e/fix-phase1-turns.spec.ts`
- Modify: `frontend/e2e/phase1-happy-path.spec.ts` (if shared assertions need `turn` / token sync)

**Interfaces:**
- Consumes: P05 `GET /api/v1/conversations/{id}/turns`, `POST /messages` (`turn`), SSE `usage` & `turn_id`; P06 `turn-token-usage` & `conversation-token-usage` UI elements.
- Produces: Deterministic Playwright E2E coverage for back-to-back turns, live + reloaded token display, null-usage hiding, and failure/reset recovery.

- [ ] **Step 1: Add failing Playwright E2E test scenarios**

Add E2E test cases covering:
1. Back-to-back Turn 1 (multi-step tool call with `usage_metadata`) → immediate Turn 2 → verify live token updates, zero reset banner, and reload persistence of both turns' token usage.
2. Failed Turn 1 followed by successful Turn 2 → verify composer unlocks without manual reload and Turn 2 succeeds cleanly.
3. Null-usage turn → verify `turn-token-usage` is hidden.

- [ ] **Step 2: Run Playwright E2E to verify new assertions fail before harness update**

Run: `pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts`
Expected: FAIL on new token/multi-turn harness assertions.

- [ ] **Step 3: Update `backend/tests/e2e_support/app.py` scripted scenarios**

Attach deterministic `usage_metadata` to scripted E2E responses (and include a dedicated prompt trigger for null-usage and recoverable failure turns inside `backend/tests/e2e_support/` only).

- [ ] **Step 4: Rebuild SPA static bundle if embedded assets changed and run full 7-command verification gate**

Run:
```bash
uv run ruff check backend
uv run mypy backend/app
uv run pytest
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
```
Expected: All 7 commands exit 0 with zero skipped critical tests.

- [ ] **Step 5: Commit E2E tests & SPA build updates**

```bash
git add backend/tests/e2e_support frontend/e2e backend/app/web/static
git commit -m "test(e2e): verify turns, live token usage, and loop race fixes"
```

---

### Task 2: Update Spec, Plan Overview & Roadmap Status

**Files:**
- Modify: `docs/specs/fix-phase1/SPEC.md` (status -> `Implemented`)
- Modify: `docs/plans/fix-phase1/00-overview.md` (status -> `Completed` + verification summary)
- Modify: `docs/plans/overview.md` (`fix-phase1` status -> `已完成`)

- [ ] **Step 1: Verify every DoD checklist item in `docs/specs/fix-phase1/SPEC.md` §6 has passing command evidence**

Cross-check P01–P07 handoffs and Task 1 command outputs.

- [ ] **Step 2: Update statuses and record actual commands & counts in `SPEC.md`, `00-overview.md`, and `docs/plans/overview.md`**

- [ ] **Step 3: Commit documentation handoff**

```bash
git add docs/specs/fix-phase1/SPEC.md docs/plans/fix-phase1/00-overview.md docs/plans/overview.md
git commit -m "docs(plans): mark fix-phase1 completed with verification handoff"
```

## 验收与交接

- 待 P07 完成后回填：全部 7 条门禁命令的实际执行输出与通过统计。
