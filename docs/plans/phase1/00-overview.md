# Phase 1 实施计划总览

> 状态：Completed  
> 适用规范：`docs/specs/phase1/SPEC.md` 0.4 或更高版本  
> 目标：把 Phase 1 拆成可由独立 subagent 实施、验证和交接的工作单元

## 1. 使用方式

每个 subagent 开始工作前必须依次阅读：

1. `AGENTS.md`。
2. 仓库级 `docs/plans/overview.md`。
3. `docs/specs/phase1/SPEC.md`。
4. 本总览。
5. 分配给自己的单个 Plan 文件。
6. 已完成前置 Plan 的交接记录和冻结契约。

如果 Plan 文件与 `docs/specs/phase1/SPEC.md` 冲突，以该 SPEC 为准并停止实施，先报告冲突。不得在自己的 Plan 中静默修改公共协议、依赖版本或其他 Plan 的文件。

“可独立执行”表示：前置 Plan 已完成后，该 Plan 可以只依赖冻结契约、Fake/Testkit 和自己声明的基础设施完成实现与自动化验证，不需要另一个正在运行的 subagent 临时配合。它不表示所有 Plan 可以从空仓库同时开始。

## 2. Plan 列表

| Plan | 名称 | 主要产物 | 前置 |
| --- | --- | --- | --- |
| P01 | [工程基线](01-foundation.md) | Python 依赖、配置、目录、Compose、后端测试入口 | 无 |
| P02 | [契约冻结与 LangChain Spike](02-contracts-langchain-spike.md) | 公共数据模型/Base 接口、golden fixtures、框架兼容性结论 | P01 |
| P03 | [PostgreSQL](03-postgres.md) | ORM、Alembic、Repository、事务原语 | P02 |
| P04 | [HTTP API](04-http-api.md) | 身份、错误、Conversation/Message API、Fake Launcher 接口 | P03 |
| P05 | [Redis Streams 与 SSE](05-redis-sse.md) | Event Store、SSE Endpoint、游标/重放/reset | P02 |
| P06 | [Provider 与 Context](06-provider-context.md) | `BaseChatModelAdapter`、compatibility profile、消息转换 | P02 |
| P07 | [Tool 系统](07-tools.md) | Registry、Executor、Ordered Coordinator、Fake Tool | P02 |
| P08 | [Agent Runner](08-agent-runner.md) | `create_agent`、Middleware、Runner、TaskRegistry | P03、P06、P07 |
| P09 | [前端 Streaming](09-frontend-streaming.md) | 前端工程与依赖、EventSource 抽象、Pinia reducer、刷新恢复 | P02 |
| P10 | [Vue 对话 UI](10-frontend-ui.md) | 对话列表、消息流、输入框、Tool 卡片 | P09 |
| P11 | [后端纵向集成](11-backend-integration.md) | HTTP → Agent → PostgreSQL/Redis → SSE 真实接线 | P04、P05、P08 |
| P12 | [打包与完整 E2E](12-packaging-e2e.md) | SPA 嵌入、单镜像、Playwright 验收 | P09、P10、P11 |
| P13 | [并行 Tool 执行维护](13-parallel-tool-execution.md) | 并行 Handler、有序结果提交、回归测试 | P07、P08 |
| P14 | [Agent Loop 分组与打字渲染](14-loop-grouped-typewriter-ui.md) | 按 Loop 分组的回复流、Tool 步骤组、实时 Markdown 动画 | P09、P10 |
| P15 | [配置层级重构](15-nested-settings.md) | 领域化 YAML、Settings、环境变量与装配迁移 | P01、P05、P07、P11、Phase 1.1、Phase 1.2 |

## 3. 依赖关系

```mermaid
flowchart TD
    P01["P01 工程基线"] --> P02["P02 契约冻结与 LangChain Spike"]

    P02 --> P03["P03 PostgreSQL"]
    P02 --> P05["P05 Redis / SSE"]
    P02 --> P06["P06 Provider / Context"]
    P02 --> P07["P07 Tool 系统"]
    P02 --> P09["P09 前端 Streaming"]
    P09 --> P10["P10 Vue 对话 UI"]

    P03 --> P04["P04 HTTP API"]
    P03 --> P08["P08 Agent Runner"]
    P06 --> P08
    P07 --> P08

    P04 --> P11["P11 后端纵向集成"]
    P05 --> P11
    P08 --> P11

    P09 --> P12["P12 打包与完整 E2E"]
    P10 --> P12
    P11 --> P12
    P07 --> P13["P13 并行 Tool 执行维护"]
    P08 --> P13
    P09 --> P14["P14 Loop 分组 / 打字渲染"]
    P10 --> P14
    P01 --> P15["P15 配置层级重构"]
    P05 --> P15
    P07 --> P15
    P11 --> P15
```

推荐执行波次：

1. P01。
2. P02，并在继续前单独 Review 契约和 Spike 结论。
3. P03、P05、P06、P07、P09 可并行，按可用 subagent 数量分批。
4. P04、P08 与 P10 可并行。
5. P11。
6. P12。

## 4. 文件所有权

- P01 独占根目录 `pyproject.toml`、`uv.lock`、基础配置和后端测试命令。
- P02 独占共享契约、公共 Fake/Testkit、OpenAPI/SSE golden fixtures。
- P03 独占 Alembic migration head 和 `db/**`。
- P04 独占 Conversation/Message HTTP 业务 Service 和 Router。
- P05 独占 Redis Event Store、SSE generator 和 Events Router。
- P06 独占 `agent/providers/**` 与 `agent/context.py`。
- P07 独占 `agent/tools/**`。
- P08 独占 Agent Factory、Middleware、Runner 与 TaskRegistry。
- P09 独占前端 API transport、streaming composable 和 Pinia streaming reducer。
- P09 同时独占前端依赖文件和 `frontend/pnpm-lock.yaml`，负责建立前端统一测试命令。
- P10 独占前端 Components、Views 和 Router；它只通过 Store 接口使用状态。
- P11 只修改依赖注入、应用装配和后端纵向集成测试，不重写前置 Plan 的业务实现。
- P12 独占 SPA 生产装配、Docker/Compose 最终配置和 Playwright E2E，不新增业务功能。
- P13 只修订 Phase 1 Tool 执行协调、Middleware 接入、相关测试与必要文档，不改变 HTTP/SSE wire format、数据库 schema 或 Tool 安全边界。
- P14 只修订 Phase 1 前端展示模型、组件、样式、相关测试与打字渲染依赖，不改变 HTTP/SSE wire format、数据库 schema 或 Store 传输状态机。
- P15 只修订配置文档、Settings/YAML、部署环境变量、应用装配和依赖配置访问路径，不改变 HTTP/SSE wire format、数据库 schema 或业务行为。

公共 `__init__.py`、`main.py`、依赖文件或契约需要变化时，subagent 必须停下并报告，由对应所有者 Plan 或后续集成 Plan统一处理。

## 5. 统一验证规则

P01 必须建立后端入口，P09 必须建立前端入口；对应入口建立后，后续 Plan 不得自行发明另一套命令：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```

每个后端 Plan 使用独立 pytest marker（例如 `plan03`）或不与其他 Plan 重叠的测试路径；每个前端 Plan 使用独立测试目录或 Vitest project/filter。完成一个 Plan 时必须：

1. 运行该 Plan 的 targeted tests。
2. 运行所有已经存在的后端或前端回归测试。
3. 对自己修改的语言运行 lint、typecheck。
4. 报告实际执行的命令及结果，不得只声明“理论可通过”。

基础设施规则：

- PostgreSQL 特性必须使用真实 PostgreSQL 验证，不能用 SQLite 代替。
- Redis Stream 行为必须使用真实 Redis 验证，不能只用 mock。
- 所有 LLM 测试使用 Fake/Scripted `BaseChatModel`，禁止访问真实 Provider。
- E2E 同步使用显式 barrier/event，不使用固定时长 `sleep` 猜测时序。

## 6. 契约变更规则

P02 完成后，下列内容视为冻结：

- HTTP 请求、响应、分页和错误 Envelope。
- SSE wire format、Agent Event 联合类型与顺序。
- PostgreSQL Message 与 LangChain Message 之间使用的数据模型。
- `BaseAgentLoopLauncher`、`BaseAgentEventSink`、`BaseChatModelAdapter`、Tool 和持久化 Base 接口。
- Completion ID、Redis Stream ID、`client_message_id` 的职责边界。
- 共享 Fake 和 golden fixtures。

后续 Plan 如果发现契约无法实现：

1. 不得局部修改契约绕过问题。
2. 记录最小复现和建议变更。
3. 将状态标记为 blocked，并回到 P02 进行一次受控契约修订。
4. 契约修订后重新运行所有依赖该契约的已完成 Plan。

## 7. Subagent 完成报告

每个 subagent 的最终报告至少包含：

- 完成的验收项。
- 修改文件列表。
- 数据库迁移、公共协议或配置是否变化。
- 实际执行的验证命令和结果。
- 未完成项、风险或对后续 Plan 的约束。
- 建议下一步启动的 Plan。
