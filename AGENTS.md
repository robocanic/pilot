# 麦芽（Mera） 仓库协作规范

本文件作用于整个仓库。“必须”“不得”和“红线”均为强制约束。

## 1. 项目概览、目录结构与技术栈

麦芽（Mera） 是一个通用 Agent 应用。Phase 1 对话脚手架已经完成建设并作为当前维护基线；仓库路线、Phase 状态和后续能力边界以 `docs/plans/overview.md` 为准，各 Phase 的具体产品与架构以对应 SPEC 和 contracts 为准。

主要目录：

```text
backend/
  app/                    # FastAPI、领域服务、Agent、数据库和 Web 装配
  tests/                  # 后端单元、集成、冒烟与测试支持
  alembic.ini             # Alembic 入口
  config.example.yaml     # 后端配置示例
frontend/
  src/                    # Vue 应用源码
  tests/                  # Vitest 测试
  e2e/                    # Playwright 端到端测试
docs/
  plans/
    overview.md           # 仓库路线与新需求工作方式
    phaseN/               # Phase 计划总览和可执行 Plans
  specs/phaseN/           # Phase 产品、架构和完成定义
  contracts/phaseN/       # 冻结协议、golden fixtures 和裁决
scripts/                  # 仓库辅助脚本
compose.yaml              # 本地基础设施与应用编排
Dockerfile                # 前后端生产镜像
pyproject.toml            # Python 项目、依赖和工具配置
uv.lock                   # Python 锁定依赖
```

当前技术栈：

- 后端：Python 3.12、uv、FastAPI、Pydantic v2/Settings、SQLAlchemy async、asyncpg、Alembic、PostgreSQL、Redis、LangChain、LangGraph、`langchain-openai`。
- 前端：Vue 3、TypeScript、Vite、pnpm、Vue Router、Pinia、Element Plus、Element-Plus-X、`markdown-it`、DOMPurify。
- 质量与交付：Ruff、mypy strict、pytest、Vitest、Playwright、Docker Compose、多阶段 Dockerfile。

## 2. 新需求工作方式

任何新需求必须按以下顺序推进：

1. 阅读 `docs/plans/overview.md`，判断需求属于已有 Phase 的补强、尚未启动的规划 Phase，还是需要新增 Phase。
2. 阅读或创建 `docs/specs/phaseN/SPEC.md`，先明确该 Phase 的范围、非目标、架构约束和完成定义；没有可执行的 Phase SPEC 时不得直接修改实现。
3. 根据 SPEC 完成必要的研究、Spike 或 ADR，并在 `docs/contracts/phaseN/` 冻结跨层协议、数据结构、外部框架行为和共享 fixtures。
4. 根据 SPEC 和 contracts 编写 `docs/plans/phaseN/00-overview.md` 及可执行的 `NN-*.md`；每个 Plan 必须声明前置、冻结输入、修改范围、交付物、禁止项、验证和交接。当环境存在 `superpowers` 或其他 Plan 编写插件时，必须优先采用 `superpowers` 的 `writing-plans` 规范组织计划内容，但文档存放路径与目录结构必须严格遵守本项目统一结构（`docs/specs/<phase>/`、`docs/contracts/<phase>/`、`docs/plans/<phase>/`），不得改存到插件默认目录。
5. 按 Plan 的依赖顺序实施。开始具体 Plan 前，必须阅读本文件、仓库 overview、当前 Phase SPEC、contracts、Phase 计划总览、当前 Plan 和前置 Plan 交接。
6. 完成实现后运行 targeted tests、相关回归、lint、typecheck 和必要 E2E，记录实际命令和结果，并更新交接与 overview 中的 Phase 状态。

执行过程中必须遵守：

- SPEC 与已冻结 contracts 同时构成 Plan 输入；发生冲突时停止实现并进行受控修订，不得在代码中形成第二套协议。
- 执行正式 Plan 时只修改其声明的路径；维护任务只修改请求范围。始终保留用户改动，不清理或重构无关代码。
- 修改前先使用 `rg` 搜索现有模型、组件、Composable、Port、Fixture 和工具；能复用或扩展时不得复制近似实现。
- 不为未来 Phase 预埋未被当前 SPEC 要求的依赖、表、字段、接口、抽象或 UI。
- 行为变化必须有测试。生产源码不得增加仅供测试使用的配置、导出、状态、分支、接口或后门；测试辅助内容必须留在测试目录。
- 执行 Plan 内的多个 Task 时，不强制逐 Task 派发 subagent，且不得在每个 Task 完成后逐一触发独立 Review；应待整个 Plan 全部完成、或仅在关键契约/并发边界需要确认实现准确性时再进行统一 Review。

## 3. 后端强制规则与红线

### 类型与边界

- 不得降低 `pyproject.toml` 中的 Ruff 和 mypy strict 配置。所有函数、方法、路由、依赖、回调、fixture 和生成器必须标注参数与返回类型。
- 业务代码不得传播无约束 `Any`，不得用裸 `# type: ignore`、双重断言或连续 `cast()` 掩盖类型问题；第三方缺失类型只能在 Adapter 边界局部、可解释地收窄。
- 可空值显式使用 `T | None`；稳定的跨层结构不得使用无约束 `dict`。
- API、外部输入、跨层数据和持久化边界使用 Pydantic v2 模型，外部输入默认 `extra="forbid"` 并在边界校验；配置使用 `BaseSettings`。
- SQLAlchemy ORM 不得直接进入 API 或 Agent 边界，必须映射为稳定的 Pydantic 模型。
- 数据库表结构、ORM 与 Alembic 迁移不得使用物理外键（`FOREIGN KEY` / `ForeignKeyConstraint`）；表间关系采用逻辑关联列加索引，引用完整性与并发一致性由事务行锁、应用 Service 与 Repository 层保障。

### Async、资源与分层

- Router、Dependency、Service、Repository、Provider、Tool 及其他 I/O 调用链使用 `async` / `await`；事件循环中禁止同步数据库、Redis、HTTP、`time.sleep()` 和其他阻塞 I/O。
- 不可替代的阻塞依赖必须隔离、限流、设置超时并记录原因；不得以线程或 executor 隐藏无界阻塞。
- 后台任务必须有明确所有者、强引用、异常收集和关闭时的取消/等待流程。清理后继续抛出 `CancelledError`，不得吞掉取消。
- 一个并发任务或事务使用一个 `AsyncSession`，不得跨 Task 共享或并发操作；禁止依赖 ORM 属性访问触发隐式 I/O。
- 依赖方向固定为 Router → Service → Repository/Port → Adapter。Router 不写 SQL、Redis 或 Agent 编排；Repository 不定义 HTTP；Agent 不依赖 FastAPI Request/Response。
- 外部调用必须设置超时；跨层错误必须转换为稳定、脱敏的应用错误并保留异常链。禁止空 `except`、吞异常或伪造成功。

### 安全与验证

- 禁止 `eval`、`exec`、不受控动态 import、任意路径访问和未隔离的命令或代码执行。需要执行不可信命令或代码时，必须先在对应 Phase SPEC 中设计隔离边界。
- Secret 只来自 Settings 或部署 secret；日志、API 和事件不得包含密钥、Authorization、完整敏感正文、原始异常或私有 Provider 状态。
- 自动化测试不得访问真实 LLM；使用 Fake/Scripted 模型。异步顺序使用 event/barrier 证明，不用固定 `sleep` 猜测。
- PostgreSQL 原生类型、约束、事务和并发必须使用真实 PostgreSQL 验证；Redis 行为必须使用真实 Redis 验证，不得只依赖 SQLite 或 mock。
- 后端统一验证命令：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
```

## 4. 前端强制规则与红线

### TypeScript、Vue 与传输边界

- 不得降低 TypeScript `strict`、`noUncheckedIndexedAccess` 或其他严格选项。
- 禁止 `any`、`as any`、双重断言和滥用非空断言。外部数据先作为 `unknown`，经运行时 parser 或 type guard 收窄后才能进入 Store 和组件。
- API、SSE 及其他外部 JSON 必须运行时校验，不得直接把 `response.json()` 断言为业务类型。
- 使用 Composition API 与 `<script setup lang="ts">`；Props、Emits、Slots、模板 ref、Store action 和 provide/inject 必须强类型。
- 组件负责呈现，Composable 负责可复用有状态逻辑，Pinia Store 负责跨组件业务状态，API/streaming client 负责传输；组件不得散落裸 `fetch`、`EventSource` 或协议 reducer。
- 监听器、连接、timer、watcher 和异步副作用必须在组件或作用域销毁时清理。
- 列表使用稳定业务 key，禁止使用数组 index 作为业务列表 key。

### 安全、样式与可访问性

- Markdown 和模型生成 HTML 必须经过 DOMPurify；禁止渲染未经清理的 `v-html`。
- 颜色和视觉常量必须通过语义 CSS token 和组件库主题变量使用，业务组件不得散落裸颜色值。
- 功能状态不能只靠颜色表达；正文对比度至少 4.5:1，控件和可见焦点至少 3:1。
- 使用语义 HTML、可访问名称和正确焦点顺序；流式状态避免每个 token 都触发屏幕阅读器播报或整棵组件树重渲染。

### 测试与验证

- Mock、Fixture、Factory 和测试辅助组件放在测试目录；优先按可访问角色和名称定位，`data-testid` 仅作最小化兜底。
- 测试必须覆盖变更涉及的状态转换、关键交互、重连/错误路径和外部数据校验；网络与流式行为使用可控 Fake，不访问真实外部服务。
- 前端统一验证命令：

```text
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```
