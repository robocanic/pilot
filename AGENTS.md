# Cloud Harness 仓库协作规范

本文件作用于整个仓库。“必须”“不得”和“红线”均为强制约束。

## 1. 项目现状与技术栈

### 当前范围

- 项目是通用 Cloud Harness，当前实施 Phase 1 对话脚手架。
- Phase 1 只交付左侧对话列表、中间消息流和输入框，不渲染右侧待办/产物面板。
- 产品与架构以 `SPEC.md` 为准；实施顺序、文件所有权和验收以 `plans/phase1/00-overview.md` 及当前 Plan 为准。
- 开始 Plan 前必须阅读本文件、完整 `SPEC.md`、总览、当前 Plan 和前置 Plan 交接。发生冲突时停止并报告，不得局部创造第二套协议。
- 租户边界是 `user`，角色预留 `user` / `admin`；Phase 1 不实现正式认证和复杂 RBAC。
- 前端只感知 Conversation 和 Message。不得建立 Run、Execution 或独立 ToolCall 业务资源。
- 一条 user Message 只触发一次 Agent Loop；同一 Conversation 同时最多运行一个 Loop。
- 无独立 Worker；Agent Loop 由单实例、单 Uvicorn worker 的 FastAPI 进程内协程执行。
- PostgreSQL 是 Conversation/Message 事实来源；Redis Streams 只暂存 SSE 事件。刷新可续传，不承诺后端重启后恢复 Loop。
- 普通接口使用 `/api/*`；生产由 FastAPI 提供 SPA，未知 `/api/*` 不得回退到 `index.html`。

### Phase 1 技术栈

- 后端：Python 3.12、uv、FastAPI、Pydantic v2/Settings、SQLAlchemy async、asyncpg、Alembic、PostgreSQL、Redis、LangChain `create_agent`、LangGraph runtime、`langchain-openai`。
- 前端：Vue 3、TypeScript、Vite、pnpm、Vue Router、Pinia、Element Plus、Element-Plus-X、`markdown-it`、DOMPurify。
- 质量工具：Ruff、mypy strict、pytest、Vitest；最终 E2E 使用 Playwright。
- Phase 1 禁止提前引入 OpenSandbox、S3/MinIO、Anthropic/Gemini/Responses Adapter、Worker/Queue、LangGraph 外部 Checkpointer、Permission、Hook、Memory 和上下文压缩。

### 工作红线

- 只修改当前 Plan 拥有的路径；保留用户改动，不清理或重构无关代码。
- 新增代码前先用 `rg` 搜索已有模型、组件、Composable、Port、Fixture 和工具；能复用或扩展时不得复制近似实现。
- 不为未来 Phase 预埋依赖、表、字段、接口、抽象或 UI。
- 禁止测试污染生产代码：生产源码不得增加仅供测试使用的常量、导出、配置、状态、分支、接口或后门。Fixture、Fake、Builder、测试数据和辅助函数必须留在测试目录。
- 应用工厂、依赖注入和 Port 只有具备真实运行时职责时，才可兼作测试接缝。
- 行为变化必须有测试。完成 Plan 前运行 targeted tests、相关回归、lint 和 typecheck，并报告实际命令与结果。
- 自动化测试不得访问真实 LLM；异步时序使用 event/barrier，不用固定 `sleep` 猜测。

## 2. 后端强制规则与红线

### 类型与模型

- 所有函数、方法、路由、依赖、回调、fixture 和生成器必须标注参数与返回类型。
- mypy 使用 strict。禁止隐式/显式 `Any`、裸 `# type: ignore` 和连续 `cast()` 掩盖问题；第三方缺失类型只能在 Adapter 边界局部收窄。
- 可空值显式使用 `T | None`；稳定结构不得以无约束 `dict` 跨层传递。
- API/领域实体、DTO、Command/Result、Agent/Tool 输入输出和事件必须使用 Pydantic `BaseModel`；配置使用 `BaseSettings`。
- 外部输入模型默认 `extra="forbid"`，在边界调用 `model_validate*`；不得使用 Pydantic v1 API 或无理由绕过校验。
- SQLAlchemy ORM 是唯一例外，不继承 `BaseModel`。ORM 不得直接进入 API/Agent，必须映射为 Pydantic 模型。

### Async 与资源

- Router、Dependency、Service、Repository、Provider、Tool、Redis 和全部 I/O 调用链使用 `async` / `await`。
- 只使用异步客户端。事件循环中禁止同步数据库/Redis/HTTP、`time.sleep()`、阻塞文件 I/O 和 `subprocess.run()`。
- 纯计算函数可用普通 `def`。默认禁止线程、`to_thread()` 和 `run_in_executor()`；不可替代的阻塞依赖必须隔离、限流、超时并记录原因。
- 结构化并发优先 `TaskGroup`。裸 `create_task()` 只允许用于应用级 `TaskRegistry`，且必须持有强引用、收集异常并在关闭时取消/等待。
- 外部调用必须超时；清理后继续抛出 `CancelledError`，不得吞掉取消。
- 一个并发任务/事务使用一个 `AsyncSession`，不得跨 Task 共享或并发操作；禁止 ORM 属性访问触发隐式 I/O。

### 分层、数据和业务边界

- 依赖方向：Router → Service → Repository/Port → Adapter。Router 不写 SQL/Redis/Agent 逻辑；Repository 不定义 HTTP；Agent 不依赖 FastAPI Request/Response。
- Middleware、Tool、Provider 不直接写 Redis；同一 Loop 的 SSE 事件只能由 Runner 有序提交给 `AgentEventSink`。
- 所有 PostgreSQL 模型使用 BIGINT Identity 主键，并包含统一的 `status(normal/deleted)`、`created_at`、`updated_at`。
- HTTP/JSON 中的 BIGINT ID 序列化为十进制字符串。业务删除只做软删除，普通查询默认过滤 `status=normal`。
- 每个用户资源查询必须在 SQL 中携带 `user_id`；跨用户访问返回 404。关键不变量同时使用数据库约束保证。
- 不建立 Run/Execution/ToolCall 表，不新增 `message_status`、`active_response_message_id` 等已删除状态。
- 标准 Agent 使用 `langchain.agents.create_agent`，Phase 1 不手写 `StateGraph`、不启用 Checkpointer。
- Tool 参数使用 Pydantic 校验；一个 assistant Message 的多个 Tool Call 顺序执行，并各自产生唯一 tool Message。
- 完整 assistant/tool Message 按 `sequence_no` 写 PostgreSQL；流式 delta 只进入 Redis。
- AI delta 遵循 OpenAI `chat.completion.chunk`；生命周期使用 `harness.*`。Redis Stream ID 与 Completion ID 不得混用。
- Provider 私有 reasoning、continuation state、密钥和原始错误不得进入 API、SSE、日志或前端。

### 错误、安全与验证

- 禁止空 `except`、吞异常和返回成功。边界错误必须转换为稳定、脱敏的应用错误并保留异常链。
- Runner 必须把未捕获 Agent 异常转换为 `harness.loop.failed`，更新 Conversation 为 `failed`，保留此前完整 Message。
- 禁止 `eval` / `exec`、不受控动态 import、任意路径或命令执行。命令/代码执行只能在后续 OpenSandbox 隔离环境中实现。
- Secret 只来自 Settings/部署 secret；日志不得包含密钥、Authorization、完整消息、敏感 Tool 输出或 `provider_state`。
- `backend/app/**` 不得包含仅由测试使用的导出、分支或清单；测试辅助代码放在 `backend/tests/**`。
- 统一验证：

```text
uv run --project backend ruff check --config backend/pyproject.toml backend
uv run --project backend mypy --config-file backend/pyproject.toml backend/app
uv run --project backend pytest backend/tests
```

PostgreSQL 特性必须在真实 PostgreSQL 验证，Redis Stream 行为必须在真实 Redis 验证，不得只用 SQLite/mock。

## 3. 前端强制规则与红线

### TypeScript 与 Vue

- `tsconfig` 必须启用 `strict` 和 `noUncheckedIndexedAccess`，不得关闭严格选项绕过问题。
- 函数、API、Store action、Props、Emits、Slots、`defineModel`、模板 ref 和 provide/inject 必须强类型。
- 禁止 `any`、`as any`、双重断言和滥用非空断言。外部数据先作为 `unknown`，经 parser/type guard 收窄后才能进入 Store。
- API/SSE JSON 必须运行时校验；不得直接 `response.json() as T`。
- 数据库 ID 统一为 `string`，不得转为 number 或参与数值运算。
- 使用 Composition API 与 `<script setup lang="ts">`；禁止新增 Options API 和 mixin。
- 复用顺序：共享视觉/交互抽组件，共享有状态逻辑抽 `useXxx` Composable，跨页面业务状态进 Pinia，纯逻辑进工具模块。
- 不创建万能组件。组件负责呈现，Composable 负责状态逻辑，Store 负责业务状态，API/streaming client 负责传输。
- 组件不得散落裸 `fetch`、`EventSource` 或 SSE reducer；监听器、连接、timer 和 watcher 必须清理。
- 持久化 Message 与临时流式状态分离；按事件 ID 去重、Completion ID 聚合文本、Tool Call `index` 聚合参数。
- 列表使用稳定业务 key，禁止数组 index。Element-Plus-X 通过项目 wrapper 使用。
- Markdown 必须经 `markdown-it` 和 DOMPurify；禁止渲染未清理的 `v-html`。

### API、SSE 与主题

- 普通请求统一经过 typed API client，只访问 `/api/*`；SSE 统一使用冻结的 streaming client/Composable。
- Redis Stream ID 和 Completion ID 使用不同字段与类型。reset、重连、重复事件、`[DONE]` 和失败必须有显式状态转换。
- 主题为浅色“中性极简”：白色背景、`#f4f4f4` 表面、`#e0e0e0` 边框、`#161616` 主文字/主按钮、`#525252` 次文字。
- 颜色必须通过语义 CSS token 和 Element Plus 主题变量使用；业务组件不得散落颜色值。
- 禁止装饰性渐变、霓虹、大面积高饱和色、玻璃拟态和过重阴影。功能色只表达成功/警告/错误/信息，且不能只靠颜色区分状态。
- 正文对比度至少 4.5:1，控件/焦点至少 3:1；键盘操作必须有清晰 `:focus-visible`。
- 使用语义 HTML、可访问名称和正确焦点顺序；流式状态避免每个 token 都触发屏幕阅读器播报或整树重渲染。

### 测试红线

- `frontend/src/**` 不得增加仅供测试使用的 props、export、全局变量、环境开关或逻辑分支。
- Mock、Fixture、Factory 和测试辅助组件放在测试目录；优先按可访问角色/名称定位，`data-testid` 仅作最小化兜底。
- 测试必须覆盖 Store reducer、SSE 重放/去重/reset、关键组件交互和错误状态，使用可控 Fake EventSource。
- 统一验证：

```text
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```
