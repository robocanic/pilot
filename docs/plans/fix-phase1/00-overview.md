# Phase 1 维护修复（`fix-phase1`）实施计划总览

> 状态：Completed（2026-12-05，v1.0 P01–P07、v2.0 F8 P08–P12、v3.0 F9 P13–P16 与 v4.0 F10 后端加固全部验收通过）  
> 适用规范：`docs/specs/fix-phase1/SPEC.md` 4.0（v1.0 F0–F7 + v2.0 F8 + v3.0 F9 + v4.0 F10）  
> 目标：在 v1.0 `Turn` 模型与 v2.0 Turn-First 协议基线上，通过 v3.0（F9）完成前端错误展示规范、HTTP/SSE 边界、组件复用与 Store/Router 治理

## 1. 开始任何 Plan 前

实施者必须依次阅读：

1. `AGENTS.md`
2. 仓库级 `docs/plans/overview.md`
3. `docs/specs/fix-phase1/SPEC.md`
4. `docs/specs/phase1/SPEC.md` 与 `docs/contracts/phase1/`（P01 修订后的冻结契约）
5. 本总览与当前分配的单个 Plan 文件（按 `superpowers:subagent-driven-development` 或 `superpowers:executing-plans` 逐 Task 勾选 `- [ ]` 执行；**F8 P08–P12 审查粒度约定**：不强制逐 Task 派发 subagent，且**不在每个 Task 后逐一 review**，待整个 Plan 全部完成、或仅在关键边界需要校验准确性时再进行统一 review）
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
| P07 | [全栈回归、E2E 与状态回写](07-e2e-and-handoff.md) | 前后端全量质量门禁、Playwright E2E（多轮对话、实时/刷新后 Token 展示、重置恢复）、文档与路线图状态回写 | 全量 DoD 验收（v1.0） | P05, P06 |
| P08 | [F8 契约冻结、共享模型与 Schemas](08-f8-contracts-and-schemas.md) | 受控修订 Phase 1 SPEC/contracts/golden fixtures；统一 `POST /conversations`、分页 `GET /turns`（去 `total_usage`）、批量 `GET /messages?turn_id=...`、按轮 SSE 与终态元数据 Schemas 及 Agent Port 更新 | F8 契约与模型 | P07 |
| P09 | [F8 PostgreSQL 索引迁移与 Repositories](09-f8-postgres-and-repositories.md) | 可逆 Alembic 迁移（用户级 `uq_messages_user_client_message` + 活跃轮倒序索引 `ix_turns_active_conversation_turn_no_desc`，零物理外键）；ORM/Entity/Repository 扩展 | F8 (DB) | P08 |
| P10 | [F8 AgentRunner、服务层、按轮 SSE 与 HTTP 路由](10-f8-runtime-services-http-sse.md) | `AgentRunner` 终态字段与事件精简；`ConversationStreamingService` 绑定固定 `turn_id`；`MessageSubmissionService` 统一新建/续轮；`ConversationService` 轮次分页与批量消息；移除旧 `POST .../messages` 与会话级 `/events` | F8 (Backend) | P08, P09 |
| P11 | [F8 前端 Turn-First Store、分页与 UI 重构](11-f8-frontend-turn-first.md) | 删除 `messages.ts` 与 `snapshot.ts`；`useTurnStore` 倒序分页 + 紧接单次批量 `GET /messages?turn_id=...`；统一 `POST /conversations`；按轮 SSE 终态零重载；移除顶部总 Token；失败内联到 Turn 卡片；向上滚动锚定加载 | F8 (Frontend) | P08 |
| P12 | [F8 全栈回归、E2E、静态包重建与收口](12-f8-e2e-and-handoff.md) | 重构 Playwright E2E（统一入口、长对话翻页、折叠即开无二次请求、终态零重载、内联错误、无快照刷新重放）；重建静态产物；7 项全仓门禁与文档状态回写 | F8 DoD 验收 | P10, P11 |
| P13 | [F9 错误翻译层、Toast 服务与 HTTP/SSE 封装加固](13-f9-errors-and-api.md) | `frontend/src/errors/` 统一中文错误映射表与 Toast 服务；`frontend/src/api/` 内核拆分（15s 超时、取消/超时区分、`#requestVoid`、`403 csrf_failed` 恢复、保留 `cause`）；`main.ts` 显式认证生命周期装配 | F9 (§9.3, §9.4) | P12 |
| P14 | [F9 Store 与 Router 边界治理](14-f9-stores-and-router.md) | 路由正则约束 + 兜底 404（`NotFoundView`）；`App.vue` 重试重定向闭环；移除 `skipNextOpenConversationId`；`EventSource` 移出 Pinia state + SSE 401/404 断连探测；`conversations.refresh` 不置顶；`turns.buckets` LRU 上限与 `messagesError` 重试；收口重叠 Facade | F9 (§9.3, §9.4, §9.6) | P13 |
| P15 | [F9 错误展示 UI 规范、组件复用抽离与流式性能优化](15-f9-components-and-ux.md) | `AppShell` 独立 `#banner` 槽；抽离 `AppThemeToggle`、`AppAccountMenu`、`AppModal`/`AppConfirmDialog`/`AppShortcutsDialog`、`AppPasswordInput`、`AppBrandLockup`、`AppEmptyStage`、`useMessageListScroll`；修复流式 `O(N)` `watch` 与认证表单校验拦截；消除发送双报与 404 状态矛盾；清理死分支 | F9 (§9.3, §9.5) | P14 |
| P16 | [F9 静态包重建、Playwright E2E、总 Review 与收口](16-f9-e2e-and-handoff.md) | 重建 `backend/app/web/static`；补充 F9 E2E 场景；P13–P15 统一总 Review；7 项全仓门禁与文档状态回写 | F9 DoD 验收 | P15 |

## 3. 依赖与执行波次

```mermaid
flowchart TD
    P01["P01 契约与公共模型"] --> P02["P02 PG turns 与去外键"]
    P01 --> P03["P03 Provider 与 Tool 加固"]
    P01 --> P06["P06 前端流恢复与 Token UI"]

    P02 --> P04["P04 Agent Loop 核心修复"]
    P03 --> P04
    P04 --> P05["P05 Services / Redis SSE / HTTP 装配"]

    P05 --> P07["P07 v1.0 全栈回归与 E2E"]
    P06 --> P07
    P07 --> P08["P08 F8 契约与 Schemas"]
    P08 --> P09["P09 F8 PG 索引与 Repositories"]
    P08 --> P11["P11 F8 前端 Turn-First 重构"]
    P09 --> P10["P10 F8 Runtime / Services / SSE / HTTP"]
    P10 --> P12["P12 F8 全栈回归、E2E 与收口"]
    P11 --> P12
    P12 --> P13["P13 F9 错误翻译、Toast 与 API 加固"]
    P13 --> P14["P14 F9 Store 与 Router 治理"]
    P14 --> P15["P15 F9 组件复用、UI 错误规范与性能"]
    P15 --> P16["P16 F9 静态包、E2E、总 Review 与收口"]
```

推荐执行波次：

1. **Wave 1–5（已完成）**：`P01` → `P02`/`P03`/`P06` → `P04` → `P05` → `P07`。
2. **Wave 6–9（已完成）**：`P08` → `P09`/`P11` → `P10` → `P12`。
3. **Wave 10**：`P13`（统一错误翻译、Toast 服务与 HTTP/SSE 封装加固）。
4. **Wave 11**：`P14`（Store 与 Router 边界治理）。
5. **Wave 12**：`P15`（组件复用抽离、错误展示规范 UI 与流式性能优化）。
6. **Wave 13**：`P16`（静态产物重建、E2E、总 Review、7 项全仓门禁与状态回写）。

## 4. 文件所有权

- **P01**：`docs/specs/phase1/SPEC.md`、`docs/contracts/phase1/**`、`backend/config.example.yaml`、`backend/app/common/config.py`、`backend/app/agent/models.py`、`backend/app/agent/contracts.py`、`backend/app/agent/__init__.py`、`backend/app/schemas/**`、共享契约测试与 `backend/tests/fakes/**`、`backend/tests/agent/fixtures/**`。
- **P02**：独占新 Alembic migration head、`backend/app/db/**` 与 `backend/tests/unit/db/**`、`backend/tests/integration/db/**`。
- **P03**：`backend/app/agent/providers/**`、`backend/app/agent/tools/base.py`、`backend/app/agent/tools/executor.py`、`backend/app/agent/tools/registry.py` 与 `backend/tests/agent/providers/**`、`backend/tests/agent/tools/**`。
- **P04**：`backend/app/agent/runner.py`、`backend/app/agent/context.py`、`backend/app/agent/middleware/**` 与 `backend/tests/agent/test_context.py`、`backend/tests/agent/test_agent_runner_*.py`。
- **P05**：`backend/app/services/**`、`backend/app/api/**`、`backend/app/main.py` 与对应 service / HTTP / SSE / vertical / smoke 测试。
- **P06**：`frontend/src/**` 与 `frontend/tests/**`。
- **P07**：`frontend/e2e/**`、`backend/tests/e2e_support/**`、`backend/app/web/static/**`（必要时重建）以及最终状态回写文档。
- **P08**：`docs/specs/phase1/SPEC.md`、`docs/contracts/phase1/**`、`backend/app/agent/models.py`、`backend/app/agent/contracts.py`、`backend/app/agent/__init__.py`、`backend/app/schemas/**`、`backend/tests/agent/test_contracts.py`、`backend/tests/agent/fixtures/contract_trace.py`、`backend/tests/unit/api/test_contracts.py`。
- **P09**：新增可逆 Alembic migration、`backend/app/db/**`、`backend/tests/unit/db/**`、`backend/tests/integration/db/**`。
- **P10**：`backend/app/agent/runner.py`、`backend/app/agent/middleware/message_persistence.py`、`backend/app/services/**`、`backend/app/api/**`、`backend/app/main.py` 及对应后端单测/集成/冒烟测试。
- **P11**：`frontend/src/**` 与 `frontend/tests/**`（含删除 `messages.ts`、`snapshot.ts`、`snapshot.test.ts`）。
- **P12**：`frontend/e2e/**`、`backend/tests/e2e_support/**`、`backend/app/web/static/**` 以及 `docs/specs/fix-phase1/SPEC.md`、`docs/plans/fix-phase1/00-overview.md`、`docs/plans/overview.md` 最终状态回写。
- **P13**：`frontend/src/errors/**`、`frontend/src/api/**`、`frontend/src/main.ts`、`frontend/src/composables/useAuthLifecycle.ts`、`frontend/src/router/index.ts`（显式装配迁移）及对应单测。
- **P14**：`frontend/src/router/index.ts`、`frontend/src/App.vue`、`frontend/src/views/NotFoundView.vue`、`frontend/src/views/useConversationWorkspace.ts`、`frontend/src/stores/**`、`frontend/src/composables/useConversationStreaming.ts` 及对应单测。
- **P15**：`frontend/src/components/**`、`frontend/src/composables/useMessageListScroll.ts`、`frontend/src/views/ConversationWorkspaceView.vue`、`frontend/src/views/LoginView.vue`、`frontend/src/views/RegisterView.vue`、`frontend/src/styles/global.css` 及对应单测。
- **P16**：`frontend/e2e/**`、`backend/app/web/static/**` 及 `docs/specs/fix-phase1/SPEC.md`、`docs/plans/fix-phase1/00-overview.md`、`docs/plans/overview.md` 最终状态回写。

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

### v2.0 F8（P08–P12）最终验收记录（2026-12-05）

- `uv run ruff check backend`：All checks passed!
- `uv run mypy backend/app`：Success: no issues found in 86 source files
- `ALL_PROXY="" all_proxy="" uv run pytest -q`：362 passed in 12.05s（真实 PostgreSQL 16 + 真实 Redis）
- `pnpm --dir frontend typecheck`：0 errors
- `pnpm --dir frontend test`：18 test files, 86 passed
- `pnpm --dir frontend build` & `./scripts/build-frontend.sh`：passed（静态产物已重建至 `backend/app/web/static`）
- Playwright E2E（`fix-phase1-turns.spec.ts`、`phase1-5-auth.spec.ts`、`phase1-happy-path.spec.ts`）：7 passed (7.2s)（覆盖统一 `POST /conversations`、25 轮倒序分页 + 单次批量 `GET /messages?turn_id=...` + 0 请求展开工具卡片 + 向上加载更早轮次、终态 0 重载、内联错误、无 `sessionStorage` 刷新重放）
- P08–P11 跨层总 Review 收口：修复 5 项 Important（失败路径 `on_before_complete` 槽位释放、`LOOP_FAILED` 零等待立即关闭 SSE、切会话经 `[]` 时重置 `followsLatest`、终态清空 `tools` 并门控 `activeTurnId`、浏览器后退回 `/` 时 `enterDraft()` 清空 `conversations.current`）及 4 项 Minor 清理。

### v3.0 F9（P13–P16）最终验收记录（2026-12-05）

- `uv run ruff check backend`：All checks passed!
- `uv run --no-sync python -m mypy backend/app`：Success: no issues found in 86 source files
- `ALL_PROXY="" all_proxy="" uv run --no-sync python -m pytest -q`：362 passed in 12.71s（真实 PostgreSQL 16 + 真实 Redis）
- `pnpm --dir frontend typecheck`：0 errors
- `pnpm --dir frontend test`：24 test files, 168 passed
- `pnpm --dir frontend build` & `./scripts/build-frontend.sh`：passed（静态产物已重建至 `backend/app/web/static`）
- Playwright E2E（`fix-phase1-turns.spec.ts`、`phase1-5-auth.spec.ts`、`phase1-happy-path.spec.ts`）：9 passed (8.4s)（含新增 404 会话中文状态页与恢复、认证表单前端校验拦截与未知路由 404/鉴权守卫、中文轮次内联错误、实时单轮 Token 展示与工具折叠零二次请求）
- 统一总 Review 收口：确认 `frontend/src/` 零 `any`/`as any`/`@ts-ignore`、零 UI 层裸出后端 `error.message`、修复密码字段 `<label>` 嵌套 `<button>` 无障碍语义问题及流式阶段实时 Token 显示被复制按钮条件误隐藏的问题。

### v4.0 F10（后端并发、协程、数据结构、多 Worker 租约与代码去重加固）验收记录（2026-12-05）

- `uv run ruff check backend`：All checks passed!
- `uv run python -m mypy backend/app`：Success: no issues found in 90 source files
- `ALL_PROXY="" all_proxy="" uv run python -m pytest -q`：370 passed in 12.93s（真实 PostgreSQL 16 + 真实 Redis，含新增 `test_f10_backend_hardening.py` 与 `0005` 可逆迁移测试）
- `uv run python -m alembic -c backend/alembic.ini upgrade head --sql`：离线全链 DDL 生成通过（`0001` → `0005`，全库零物理外键）
