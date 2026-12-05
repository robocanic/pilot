# Phase 1 维护修复（`fix-phase1`）实施计划总览

> 状态：Completed（2026-12-05，全部 P01–P07、最终整分支审查与 7 项全仓门禁全部通过）  
> 适用规范：`docs/specs/fix-phase1/SPEC.md` 1.0  
> 目标：引入无物理外键的 `Turn` 领域与持久化模型、端到端实时 Token 展示，并收口主 Agent Loop 的高/中优先级竞态与健壮性缺陷

## 1. 开始任何 Plan 前

实施者必须依次阅读：

1. `AGENTS.md`
2. 仓库级 `docs/plans/overview.md`
3. `docs/specs/fix-phase1/SPEC.md`
4. `docs/specs/phase1/SPEC.md` 与 `docs/contracts/phase1/`（P01 修订后的冻结契约）
5. 本总览与当前分配的单个 Plan 文件（按 `superpowers:subagent-driven-development` 或 `superpowers:executing-plans` 逐 Task 勾选 `- [ ]` 执行）
6. 已完成前置 Plan 的交接记录

若实施过程中发现 Plan 与 SPEC 或已冻结契约冲突，必须停止实施并回到对应文档层做受控修订，不得在代码中自行发明第二套协议。

## 2. Plan 列表

| Plan | 名称 | 主要产物 | 覆盖修复项 | 前置 |
| --- | --- | --- | --- | --- |
| P01 | [契约冻结与公共模型](01-contracts-and-models.md) | 受控修订 Phase 1 SPEC/contracts/golden fixtures；`llm.stream_usage` 配置；`Turn` / `TurnUsage` / `BaseAgentEventSinkFactory` 模型与 Schemas；共享 Fakes 更新 | F0–F3, F7 契约 | 无 |
| P02 | [PostgreSQL `turns` 表与去物理外键](02-postgres-turns-and-no-fk.md) | 唯一 Alembic 迁移（建 `turns`、加 `messages.turn_id`、切 `uq_messages_turn_tool_call`、拆存量 4 个物理外键、历史回填）；ORM 同步；`TurnRepository` 与 `Message`/`Conversation` Repository 更新 | F0, F5 (DB) | P01 |
| P03 | [Provider `stream_usage` 与 Tool 加固](03-provider-usage-and-tools.md) | `supports_stream_usage` + `llm.stream_usage` 覆写与 Adapter 接线；`RESERVED_CONTEXT_FIELDS` 补 `turn_id`；`ToolExecutor` 脱敏异常日志；`ToolRegistry` schema-only stub | F0 (Provider), F4 (Tool), F7 (Tool) | P01 |
| P04 | [Agent Loop 核心修复](04-agent-loop-core.md) | `RepositoryMessagePersistence` 接入 `Turn`（TTFT/计数/usage/主线窗口 `load_context`）；F2 终态时序与 `after_model` 顺序固定；F3 `invalid_tool_calls` 方案 A 自愈；F4 脱敏结构化日志；F6 `chunk_position == "last"` 与 `_repair_cancelled` 有界超时 | F0 (Runtime), F2–F6 | P02, P03 |
| P05 | [后端服务、Redis `turn_id` 流与 HTTP 装配](05-services-streaming-http.md) | `MessageSubmissionService` 同事务建 `Turn`；`TaskRegistry` 释放对齐与 `shutdown` 有界超时；`LoopRecoveryService` 直查 `turns(running)`；Redis `turn:{turn_id}` 隔离与 `RUNNING/0-0` 冷启动等待；`BaseAgentEventSinkFactory`；Turn 只读 HTTP 接口与 `main.py` 装配 | F0 (HTTP), F1, F2, F5–F7 | P04 |
| P06 | [前端流恢复与实时 Token 展示](06-frontend-recovery-and-tokens.md) | 前端消费 `turn_id` 与 `usage` 协议；修复 `STREAM_RESET`/`corrupt_event` 刷新 Conversation 状态解除输入锁死；拉取历史生效 Turn 用量；`AppAgentLoop` 与工作区实时/历史展示 Tokens | F0 (UI), F1 (FE) | P01 |
| P07 | [全栈回归、E2E 与状态回写](07-e2e-and-handoff.md) | 前后端全量质量门禁、Playwright E2E（多轮对话、实时/刷新后 Token 展示、重置恢复）、文档与路线图状态回写 | 全量 DoD 验收 | P05, P06 |

## 3. 依赖与执行波次

```mermaid
flowchart TD
    P01["P01 契约与公共模型"] --> P02["P02 PG turns 与去外键"]
    P01 --> P03["P03 Provider 与 Tool 加固"]
    P01 --> P06["P06 前端流恢复与 Token UI"]

    P02 --> P04["P04 Agent Loop 核心修复"]
    P03 --> P04
    P04 --> P05["P05 Services / Redis SSE / HTTP 装配"]

    P05 --> P07["P07 全栈回归与 E2E"]
    P06 --> P07
```

推荐执行波次：

1. **Wave 1**：`P01`（必须先完成并确认冻结契约，后续波次才能启动）。
2. **Wave 2**：`P02`、`P03`、`P06`（文件所有权互不重叠，可并行执行）。
3. **Wave 3**：`P04`。
4. **Wave 4**：`P05`。
5. **Wave 5**：`P07`。

## 4. 文件所有权

- **P01**：`docs/specs/phase1/SPEC.md`、`docs/contracts/phase1/**`、`backend/config.example.yaml`、`backend/app/common/config.py`、`backend/app/agent/models.py`、`backend/app/agent/contracts.py`、`backend/app/agent/__init__.py`、`backend/app/schemas/**`、共享契约测试与 `backend/tests/fakes/**`、`backend/tests/agent/fixtures/**`。
- **P02**：独占新 Alembic migration head、`backend/app/db/**` 与 `backend/tests/unit/db/**`、`backend/tests/integration/db/**`。
- **P03**：`backend/app/agent/providers/**`、`backend/app/agent/tools/base.py`、`backend/app/agent/tools/executor.py`、`backend/app/agent/tools/registry.py` 与 `backend/tests/agent/providers/**`、`backend/tests/agent/tools/**`。
- **P04**：`backend/app/agent/runner.py`、`backend/app/agent/context.py`、`backend/app/agent/middleware/**` 与 `backend/tests/agent/test_context.py`、`backend/tests/agent/test_agent_runner_*.py`。
- **P05**：`backend/app/services/**`、`backend/app/api/**`、`backend/app/main.py` 与对应 service / HTTP / SSE / vertical / smoke 测试。
- **P06**：`frontend/src/**` 与 `frontend/tests/**`。
- **P07**：`frontend/e2e/**`、`backend/tests/e2e_support/**`、`backend/app/web/static/**`（必要时重建）以及最终状态回写文档。

## 5. 统一验证规则

每个 Plan 完成时先跑 targeted tests，再跑变更语言相关的静态检查与已有回归；最终 P07 必须全量通过：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
```

基础设施与测试红线：
- PostgreSQL 迁移、去物理外键、部分唯一索引与并发事务必须用真实 PostgreSQL 验证。
- Redis Streams 轮次隔离与冷启动等待必须用真实 Redis 验证。
- 竞态消除必须使用 `asyncio.Event` / barrier 确定性证明，禁止使用固定 `sleep` 猜测。
- 自动化测试不得访问真实 LLM 或外部网络。

## 6. 最终验收记录（2026-12-05）

- `uv run ruff check backend`：All checks passed!
- `uv run mypy backend/app`：Success: no issues found in 86 source files
- `ALL_PROXY="" all_proxy="" uv run pytest -q`：353 passed in 11.39s（真实 PostgreSQL 16 + 真实 Redis）
- `pnpm --dir frontend typecheck`：0 errors
- `pnpm --dir frontend test`：19 test files, 91 passed
- `pnpm --dir frontend build` & `./scripts/build-frontend.sh`：passed
- Playwright E2E（`fix-phase1-turns.spec.ts`、`phase1-5-auth.spec.ts`、`phase1-happy-path.spec.ts`）：6 passed (6.6s)
- 整分支最终审查与修复波次收口：修复了 1 项生产 12 秒 SSE `[DONE]` 排空停顿（Critical）、3 项跨层并发/恢复缺陷（`fail_and_repair` 终态守卫、单语句 `LEFT JOIN LATERAL` MVCC 快照、前端 `conversations.refresh` 竞态与 `reset + running` 重连横幅）及 4 项文档/Schema/测试清理。
