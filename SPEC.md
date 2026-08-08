# Cloud Harness 工程初始化规范

> 状态：Draft  
> 规范版本：0.4  
> 当前实施范围：Phase 1 — 对话脚手架  
> 最终形态：左侧对话列表、中间对话流、右侧待办与产物列表

## 1. 文档目的

本文档定义一个通用 Cloud Harness 的工程边界、技术架构、阶段规划和 Phase 1 验收标准。

项目暂不绑定具体业务。第一阶段实现可运行的对话脚手架以及通用 Tool Call 基础设施，并确保数据模型、Agent 运行方式和 SSE 协议可以在后续加入待办、产物及 OpenSandbox，而不需要推翻现有设计。

## 2. 已确认的产品与技术决策

以下内容视为已确认约束：

1. 前端使用 Vue 3、TypeScript 和 SPA。
2. 生产构建中，前端静态产物嵌入后端镜像，由 FastAPI 直接提供。
3. `/api/*` 是唯一的后端接口命名空间；`/` 及其他非 `/api/*` 的前端路由返回 SPA。
4. 后端使用 Python、FastAPI、Pydantic、Pydantic Settings、LangChain Agent、LangGraph runtime 和 PostgreSQL；标准 Agent Loop 使用 `langchain.agents.create_agent`，Phase 1 不手写 `StateGraph`。
5. 资源隔离以 `user` 为边界，不引入 Workspace、Organization 或 Tenant 实体。
6. 用户预留 `user` 和 `admin` 两个角色；Phase 1 不实现复杂 RBAC。
7. 不设置独立 Worker。每个 Conversation 同时最多运行一个 Agent Loop，由接收请求的 FastAPI 进程创建后台协程执行。
8. 一条用户消息只触发一次 Agent Loop，不支持对同一消息重新生成或创建多次执行记录；一个 Agent Loop 内可以包含多次模型调用、多个 assistant Message 和多个 Tool Message。
9. 浏览器断开不会终止 Agent Loop；Agent 产生的事件先写入临时事件缓冲，再由 SSE 接口读取。
10. SSE 需要覆盖浏览器刷新、EventSource 断线重连和短暂网络故障，不保证在后端进程重启后继续原 Agent Loop。
11. Phase 1 实现通用 Tool Registry、参数校验、执行器和 Tool Message 持久化，但不接入 OpenSandbox、待办工具、产物工具和 S3；测试使用无业务副作用的 Fake LangChain Tool。
12. 后续产物文件使用 S3 兼容对象存储，数据库只保存元数据。
13. Phase 1 以 OpenAI-compatible Chat Completions API 作为 Provider 接入基线，以覆盖 OpenAI、DeepSeek、Qwen 等兼容服务；Provider Adapter 必须向 LangChain Agent 提供标准 `BaseChatModel`，Provider 原始响应不得直接透传到业务层或浏览器。
14. 依赖按阶段引入。后续阶段才会使用的 SDK 不得提前加入 Phase 1 依赖。
15. 前后端业务模型不引入独立的 Run、Execution 或 ToolCall 资源；Agent Loop 状态属于 Conversation，用户输入、assistant 输出、Tool Call 和 Tool Result 统一以有序 Message 历史表示。
16. 浏览器收到的 AI Message 增量采用 OpenAI Chat Completions `chat.completion.chunk` 数据结构；Tool 和 Agent Loop 生命周期使用 `harness.*` 应用事件。
17. SSE delta 只进入 Redis，不写入 PostgreSQL；每次模型调用形成的完整 assistant Message 和每个 Tool Message 都必须按顺序持久化。
18. Phase 1 按第 3 节定义的独立 Plan 实施；公共契约和 Fake/Fixture 必须先冻结，后续 Plan 不得在自己的范围内静默修改共享协议。

## 3. 阶段规划

### Phase 1：对话脚手架

目标是跑通下面的最小闭环：

```text
进入应用
  → 查看或创建对话
  → 发送用户消息
  → 后端后台协程运行 Agent Loop
  → 模型可能产生 Tool Call
  → 后端执行 Tool 并把 Tool Result 交回模型
  → 重复模型调用和 Tool 执行，直到产生最终回复
  → 浏览器通过 SSE 接收标准 Chat Completion 消息增量和 harness 生命周期事件
  → 刷新页面
  → 从最后已消费事件继续接收
  → 完整 assistant/Tool Message 按生成顺序持久化
```

Phase 1 包含：

- 左侧对话列表。
- 中间消息列表和消息输入框。
- 对话及完整 Message 历史的 PostgreSQL 持久化。
- 基于 `langchain.agents.create_agent`、由 LangGraph runtime 执行并支持多轮 Tool Call 的标准 Agent Loop。
- 通用 Tool Registry、Pydantic 参数校验、顺序执行器和测试用 Fake Tool。
- OpenAI-compatible Chat Completions Provider 配置、LangChain Message 归一化和 SSE 转换。
- 基于 Redis Streams 的 Conversation 临时事件缓冲。
- 可在页面刷新后续接的 SSE。
- 用户维度的数据隔离基础。
- 开发身份提供器，不包含登录页面和正式认证流程。
- SPA 构建并嵌入 FastAPI。

Phase 1 不包含：

- 右侧面板。
- 具有产品业务语义的 Agent 待办 Tool。
- 具有产品业务语义的产物持久化 Tool。
- S3/MinIO。
- OpenSandbox。
- 文件上传、图片、视频或文档预览。
- OpenAI Responses、Anthropic 和 Gemini Provider Adapter/SDK。
- 正式注册、登录、OIDC 或复杂 RBAC。
- Permission Mode、用户审批和可恢复 interrupt。
- 对外开放的 Hook 插件系统。
- 用户长期 Memory 和上下文压缩。
- LangGraph Checkpointer 和 Store。
- 后端重启后的 Agent Loop 恢复。
- 独立 Worker 或任务队列。

#### Phase 1 实施 Plan

Phase 1 拆为 12 个可独立执行和验证的 Plan。这里的“独立”表示：前置 Plan 已完成后，subagent 可以只依赖冻结契约、Fake/Testkit 和自己声明的基础设施完成实现与自动化验证，不需要其他正在运行的 subagent 临时配合；它不表示所有 Plan 可以从空仓库同时开始。

| Plan | 名称 | 主要产物 | 前置 |
| --- | --- | --- | --- |
| P01 | 工程基线 | Python 依赖、配置、目录、Compose、后端测试入口 | 无 |
| P02 | 契约冻结与 LangChain Spike | 公共 DTO/Base 接口、golden fixtures、框架兼容性结论 | P01 |
| P03 | PostgreSQL | ORM、Alembic、Repository、事务原语 | P02 |
| P04 | HTTP API | 身份、错误、Conversation/Message API、Fake Launcher 接口 | P03 |
| P05 | Redis Streams 与 SSE | Event Store、SSE Endpoint、游标、重放和 reset | P02 |
| P06 | Provider 与 Context | `BaseChatModelAdapter`、compatibility profile、消息转换 | P02 |
| P07 | Tool 系统 | Registry、Executor、Ordered Coordinator、Fake Tool | P02 |
| P08 | Agent Runner | `create_agent`、Middleware、Runner、TaskRegistry | P03、P06、P07 |
| P09 | 前端 Streaming | 前端工程与依赖、EventSource 抽象、Pinia reducer、刷新恢复 | P02 |
| P10 | Vue 对话 UI | 对话列表、消息流、输入框、Tool 卡片 | P09 |
| P11 | 后端纵向集成 | HTTP → Agent → PostgreSQL/Redis → SSE 真实接线 | P04、P05、P08 |
| P12 | 打包与完整 E2E | SPA 嵌入、单镜像、Playwright 验收 | P09、P10、P11 |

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
```

推荐执行波次：

1. P01。
2. P02；它完成后必须单独 Review 契约、golden fixtures 和 LangChain Spike 结论。
3. P03、P05、P06、P07、P09 可以并行，按可用 subagent 数量分批。
4. P04、P08 与 P10 可以并行。
5. P11。
6. P12。

详细执行说明位于 `plans/phase1/`。每个 Plan 文件必须能够直接作为 subagent 的工作说明，并明确：

- 前置 Plan、允许并行的 Plan 和冻结输入。
- 独占修改路径以及不得修改的共享文件。
- 明确交付物、禁止越界内容和交接要求。
- Targeted tests、全量回归、lint 和 typecheck 命令。
- 需要真实 PostgreSQL/Redis 还是只能使用 Fake 的验证边界。

P01 独占 `backend/pyproject.toml`、`backend/uv.lock`、基础配置和后端测试命令；P02 独占公共契约、共享 Fake/Testkit 和 golden fixtures；P03 独占 Alembic migration head；P09 独占前端依赖和 `frontend/pnpm-lock.yaml`。其他 Plan 如果发现冻结契约无法实现，必须停止并返回 P02 做受控修订，不能在自己的实现中产生第二套协议。

### Phase 2：Agent 待办

增加 Agent Tool，例如 `set_todos`：

- 复用 Phase 1 的 Tool Registry、执行器和 assistant/Tool Message 持久化结构。
- Tool 接收某个对话的完整待办快照。
- Tool 调用及结果作为 Agent 轨迹持久化。
- 当前待办以结构化数据持久化到对话。
- 新一轮 Agent Loop 构建上下文时注入当前待办。
- 右侧增加只读待办列表。
- 待办状态至少包含 `pending`、`in_progress`、`completed` 和 `cancelled`。
- 是否允许用户手工编辑待办，留到 Phase 2 单独决策。

### Phase 3：产物与对象存储

增加 Agent Tool，例如 `persist_artifact`：

- Agent 只有显式调用该 Tool，文件才会成为永久产物。
- 未调用 Tool 的临时文件不进入产物列表。
- 文件正文存入 S3 兼容对象存储。
- PostgreSQL 保存归属、文件名、MIME、大小、哈希、对象 Key 和来源 Message。
- 右侧增加产物列表、下载及按 MIME 类型提供的安全预览。
- 本地开发默认使用 MinIO；生产通过 S3-compatible 配置切换实现。

### Phase 4：OpenSandbox

增加命令和代码执行能力：

- 引入 OpenSandbox SDK 和应用侧 `SandboxService` 抽象。
- 明确 Sandbox 与 Conversation 的绑定关系。
- 明确 TTL、资源配额、出网策略、密钥注入和文件回收策略。
- Sandbox 中的文件只有通过 `persist_artifact` 才能进入永久对象存储。
- 本地使用 Docker runtime；生产预留 Kubernetes runtime。

OpenSandbox 生命周期细节不在本文档的 Phase 1 范围内，进入 Phase 4 前应新增独立 ADR。

### Phase 5：生产能力扩展

- 正式认证与授权。
- 管理员能力和可扩展 RBAC。
- Anthropic-compatible Provider。
- Gemini-compatible Provider。
- OpenAI Responses-compatible Provider；可供原生支持 `/responses` 的 OpenAI、Qwen 等服务使用。
- 用户级模型配置或 BYOK。
- 限流、配额、成本统计和审计。
- 多副本下 Conversation Agent Loop 的所有权和租约策略。
- OpenTelemetry 等完整可观测性。
- Permission Mode，包括 Tool 可见性过滤、执行前授权以及需要用户确认时的中断和恢复。
- 应用级 Hook 系统，并通过 Adapter 映射到 LangChain Agent Middleware 生命周期。
- 用户级长期 Memory，以及与 Conversation Message、Agent 工作状态相互独立的存储边界。
- 上下文压缩和派生摘要；原始 PostgreSQL Message 不因压缩而删除或覆盖。
- 如未来确有需求，再评估独立 Worker；它不是当前架构的默认方向。

## 4. Phase 1 总体架构

Phase 1 的领域关系固定为：

```text
Conversation 1 ── N Message
Conversation 1 ── 0..1 正在运行的 Agent Loop
User Message 1 ── 0..N 本轮生成的 assistant / tool Message
Assistant Message 1 ── 0..N Function Tool Call
Function Tool Call 1 ── 1 Tool Message
```

Agent Loop 是 Conversation 当前的一段运行行为，不是可独立查询、持久化或暴露给前端的业务实体。一次 Agent Loop 由一条 user Message 触发，内部可以多次调用模型和 Tool。LangChain Agent、LangGraph runtime、Provider 或日志系统可以产生技术执行 ID，但它不得演变为数据库表、HTTP 资源或前端领域对象。

Tool Call 在 Agent Loop 运行期间可以暂时没有 Tool Message；Agent Loop 进入 `idle` 或 `failed` 等终态前，每个已持久化 Tool Call 都必须恰好有一个对应 Tool Message。

```mermaid
flowchart LR
    SPA["Vue SPA"]
    API["FastAPI HTTP API"]
    SSE["FastAPI SSE Endpoint"]
    Tasks["In-process Task Registry"]
    Agent["LangChain Agent Coroutine<br/>LangGraph Runtime"]
    Tools["Tool Registry / Executor"]
    PG[("PostgreSQL")]
    Redis[("Redis Streams")]
    LLM["OpenAI-compatible Chat Completions API"]

    SPA -->|"普通 HTTP"| API
    SPA -->|"EventSource"| SSE
    API --> PG
    API -->|"asyncio.create_task"| Tasks
    Tasks --> Agent
    Agent --> LLM
    Agent -->|"validated Tool Call"| Tools
    Tools -->|"Tool Result"| Agent
    Agent -->|"临时事件 XADD"| Redis
    Agent -->|"完整 assistant/Tool Message 与 Conversation 状态"| PG
    SSE -->|"XREAD"| Redis
    SSE -->|"鉴权与 Conversation 状态"| PG
```

### 4.1 为什么使用 Redis Streams

Redis Streams 在 Phase 1 中是实际需要的依赖，不是为未来预留：

- Agent 协程和 SSE HTTP 连接彼此解耦。
- 浏览器连接断开时，Agent 仍可继续执行和写事件。
- 新 SSE 连接可按事件 ID 回放未消费事件。
- 事件缓冲不依赖某一条 SSE HTTP 连接，为后续设计多副本方案保留空间。
- 事件只需临时保留，不要求成为 PostgreSQL 中的永久事件日志。

Redis 不承担以下职责：

- 不作为对话或消息的最终数据源。
- 不承诺后端整体重启后的 Agent Loop 恢复。
- 不作为 Agent 任务队列。

### 4.2 无 Worker 的运行约束

Agent Loop 必须由应用级 `TaskRegistry` 管理，并以 `conversation_id` 作为唯一 Key：

- 使用 `asyncio.create_task()` 创建后台协程。
- 同一 `conversation_id` 已存在活动 Task 时，拒绝再次创建。
- Registry 必须持有 Task 的强引用，不能让 Task 被垃圾回收。
- Task 完成后通过 done callback 从 Registry 移除。
- 所有未捕获异常必须转换为 `harness.loop.failed` 事件，并将 Conversation 的 `agent_status` 更新为 `failed`。
- HTTP 请求断开不得取消后台 Task。
- 应用关闭时允许取消未完成 Task。
- 应用启动时，将数据库中 `agent_status=running` 的 Conversation 更新为 `failed`，错误码为 `server_restarted`；同时为已持久化但缺少匹配 tool Message 的 Tool Call 补写脱敏的终止 Tool Message，保证后续上下文不存在悬空 Tool Call。该操作只修复数据库历史，不恢复 Agent Loop。

Phase 1 不承诺 Agent Loop 跨进程恢复，这是“不使用 Worker”和“不要求覆盖后端重启”的直接结果。

由于 Agent Task 只存在于创建它的 Python 进程内，Phase 1 明确限制为：

- 一个 FastAPI 应用实例。
- Uvicorn `workers=1`。
- Kubernetes 部署时 `replicas=1`。

如果未来需要多副本，必须先围绕 Conversation 设计执行实例所有权、租约和过期接管机制。仅共享 Redis Stream 不能解决 Agent Task 的所有权问题，也不能直接把 Uvicorn worker 数量调大。

## 5. 前端技术方案

### 5.1 选型

Phase 1 使用：

- Vue 3。
- TypeScript。
- Vite。
- pnpm。
- Vue Router。
- Pinia。
- Element Plus。
- Element-Plus-X 的稳定版本，npm 包名为 `vue-element-plus-x`。
- `markdown-it` 用于 Markdown。
- DOMPurify 用于清理模型生成的 HTML。

选择 Element-Plus-X 的原因：

- 面向 Vue 3 和 Element Plus。
- 已提供 Bubble、BubbleList、XSender、Thinking、ThoughtChain 等 AI 对话组件。
- 可以只使用 UI 组件，不采用其请求和流协议。
- 与 Element Plus 配合后，可以覆盖对话之外的常规管理界面。

备选方案：

| 方案 | 结论 |
| --- | --- |
| Element Plus + Element-Plus-X | 采用；Vue 原生、AI 组件覆盖较完整 |
| TDesign Vue Next + Chat | 保留备选；基础组件成熟，但 Chat 子包当前成熟度和组件面较弱 |
| Ant Design X | 不采用；核心实现面向 React |

参考：

- [Element-Plus-X](https://element-plus-x.com/)
- [TDesign Chat](https://www.npmjs.com/package/%40tdesign-vue-next/chat)
- [Ant Design X](https://x.ant.design/components/overview/)

### 5.2 组件库隔离

业务代码不得在页面中大面积直接使用 AI 组件库 API。至少封装：

- `AppMessageBubble`
- `AppMessageList`
- `AppChatComposer`
- `AppConversationItem`
- `AppToolCallCard`
- `AppMarkdown`

SSE、Conversation 状态和 Message 由应用自己的 Store 管理。不得把 Element-Plus-X 的请求 Hook 作为领域层协议，以免后续组件库升级影响后端协议。

### 5.3 页面与路由

Phase 1 路由：

| 路径 | 行为 |
| --- | --- |
| `/` | 新对话或最近对话 |
| `/c/:conversationId` | 指定对话 |

桌面布局：

```text
┌──────────────────┬────────────────────────────────────┐
│ 对话列表         │ 消息流                             │
│                  │                                    │
│                  │                                    │
│                  ├────────────────────────────────────┤
│                  │ 输入框                             │
└──────────────────┴────────────────────────────────────┘
```

移动端允许左侧列表折叠为 Drawer。Phase 1 不渲染空的右侧占位栏。

### 5.4 前端状态

Pinia 至少包含：

- `sessionStore`：当前开发用户及运行配置。
- `conversationStore`：对话列表、当前对话、`agent_status` 和分页。
- `messageStore`：当前对话的已持久化 user、assistant 和 tool Message。
- `conversationStreamStore`：当前 Conversation 的 EventSource、按 Completion ID 分组的 `streamingMessages`、Tool 执行展示状态、最后事件 ID、重连状态和错误。这是传输状态，不是新的业务模型。

流式消息必须与数据库消息分开表示：

- Conversation 的 `agent_status=running` 时，`chat.completion.chunk` 按其 JSON `id` 聚合为临时 assistant Message；文本增量按顺序拼接，`delta.tool_calls[]` 按 `index` 聚合参数。
- 一个 Agent Loop 可以出现多个 Completion ID。`finish_reason=tool_calls` 只表示当前模型调用结束，前端不得把它误判为整个 Agent Loop 完成。
- `harness.message.persisted` 到达后，将对应的临时 assistant/tool 展示替换或合并为后端正式 Message。
- `harness.loop.completed` 和随后唯一的 `data: [DONE]` 表示整个 Agent Loop 成功结束；此时同步 Message 列表并清理本轮临时状态。
- reducer 必须按 SSE 事件 ID 去重。
- 每消费一个事件，把 `request_message_id`、最后事件 ID、已聚合的 `streamingMessages` 和 Tool 展示状态一起写入 `sessionStorage`，Key 至少包含当前 `user_id` 和 `conversation_id`。
- 页面刷新后先恢复临时消息和 Tool 状态，再从保存的事件 ID 之后续接；如果本地快照不存在或不属于当前 user Message，则从 `0-0` 回放当前 Redis Stream。
- 用户发送新消息前清理该 Conversation 的旧快照；Agent Loop 结束并完成消息同步后，也清理对应快照。

## 6. 后端技术方案

### 6.1 Phase 1 依赖

生产依赖：

- Python 3.12 或项目初始化时验证过的更高兼容版本
- uv
- FastAPI
- Uvicorn
- Pydantic
- Pydantic Settings
- SQLAlchemy 2.x Async
- asyncpg
- Alembic
- LangChain，使用 `langchain.agents.create_agent` 和 Agent Middleware
- LangGraph，作为 LangChain Agent 的底层 runtime；Phase 1 不直接构建 `StateGraph`
- `langchain-openai`，用于 OpenAI-compatible Chat Completions
- redis-py 的 asyncio 客户端
- HTTP 客户端依赖，由模型集成统一管理

开发与测试依赖：

- pytest
- pytest-asyncio
- Ruff
- mypy
- Vitest
- Playwright

Phase 1 明确不安装：

- OpenSandbox SDK。
- boto3 或其他 S3 SDK。
- MinIO SDK。
- Anthropic SDK。
- Gemini SDK。
- `langgraph-checkpoint-postgres` 或其他外部 Checkpointer 集成。
- Celery、ARQ、Dramatiq 或其他 Worker/Queue 框架。
- OpenTelemetry SDK。

### 6.2 后端模块边界

建议目录：

```text
backend/
  pyproject.toml
  uv.lock
  alembic.ini
  config.example.yaml
  app/
    api/
      dependencies.py
      v1/
        conversations.py
        events.py
        messages.py
        system.py
    agent/
      contracts.py
      context.py
      dto.py
      events.py
      factory.py
      middleware/
        limits.py
        persistence.py
        tools.py
      runner.py
      providers/
        base.py
        openai_chat_completions.py
      tools/
        base.py
        executor.py
        registry.py
    core/
      config.py
      errors.py
      logging.py
    db/
      base.py
      session.py
      migrations/
      models/
        user.py
        conversation.py
        message.py
      repositories/
        conversations.py
        messages.py
        users.py
    schemas/
      conversation.py
      message.py
      provider.py
      sse.py
      tool.py
    services/
      agent_loop_launcher.py
      conversations.py
      loop_recovery.py
      message_submission.py
      streaming.py
      task_registry.py
    web/
      static/
    main.py
  tests/
frontend/
  package.json
  pnpm-lock.yaml
  src/
    api/
    components/
    composables/
    router/
    stores/
    styles/
    types/
    views/
  e2e/
  tests/
contracts/
  phase1/
plans/
  phase1/
compose.yaml
Dockerfile
```

Repository 负责数据库访问；Service 负责编排业务；API 层只处理协议、依赖注入和错误映射。Agent 层不得直接依赖 FastAPI Request 或 Response。

目录职责：

- `agent/factory.py`：使用 Provider Adapter、Tool Registry、System Prompt 和 Middleware 构建 `create_agent` 实例，不包含 HTTP 逻辑。
- `agent/context.py`：把 PostgreSQL Message 和服务端私有 `provider_state` 转换为 LangChain Message，并负责上下文边界。
- `agent/contracts.py` 和 `agent/dto.py`：保存 P02 冻结的内部 Base 接口与 DTO；公共类型由 `agent/__init__.py` 统一导出，后续 Plan 只能消费，不能各自复制一套。
- `agent/middleware/`：实现 Message 持久化、顺序 Tool 执行和调用限制等 Agent 生命周期约束。
- `agent/runner.py`：在后台协程中运行 Agent、转换流式事件并维护 Agent Loop 终态；它是本轮 Agent Loop 唯一允许调用出站 `BaseAgentEventSink` 的编排组件，Redis Adapter 在该 Base 接口后执行实际 `XADD`。
- `db/models/`：SQLAlchemy ORM 模型，描述 PostgreSQL 表、字段、关系和约束。
- `db/repositories/`：封装 SQLAlchemy 查询和写入，不定义 HTTP 请求响应。
- `schemas/`：Pydantic 模型，负责 API/SSE 的输入校验、输出序列化和 OpenAPI Schema，不创建数据库表。

`schemas/` 中的典型类型包括：

- `ConversationCreate`
- `ConversationUpdate`
- `ConversationResponse`
- `ConversationListResponse`
- `MessageCreate`
- `MessageResponse`
- `OpenAIChatCompletionChunk`
- `HarnessEventEnvelope`
- `ToolDefinition`
- `ToolCall`
- `ToolResult`

API 不得直接返回 SQLAlchemy ORM 对象。数据库结构和外部 API 契约需要能够独立演进，例如 ORM 中的 `provider_state`、内部 `metadata` 和错误字段不得自动进入 `MessageResponse`。

## 7. 用户隔离与认证边界

### 7.1 数据隔离模型

不创建 `tenant_id`。所有顶级业务记录显式包含 `user_id`：

- Conversation
- Message
- 后续的 Todo
- 后续的 Artifact
- 后续的 Sandbox

所有 Repository 查询都必须要求 `user_id` 参数。通过其他用户的资源 ID 访问时返回 `404`，避免泄露资源存在性。

### 7.2 Phase 1 开发身份

Phase 1 不实现登录 UI。使用可替换的 `CurrentUserProvider` 依赖：

- `DEV_AUTH_ENABLED=true` 时，根据 `DEV_USER_ID` 返回预置开发用户。
- 初始化命令创建该用户。
- 用户角色为 `user` 或 `admin`。
- `admin` 在 Phase 1 不自动获得跨用户读取权限。
- 非开发环境若未配置正式身份提供器，应拒绝启动，而不是隐式启用匿名管理员。

后续接入正式认证时，只替换 `CurrentUserProvider`，不修改各业务 API 的用户隔离方式。

## 8. PostgreSQL 数据模型

所有时间使用 UTC `timestamptz`。实体主键统一使用 PostgreSQL `BIGINT GENERATED ALWAYS AS IDENTITY`，外键统一使用 `BIGINT`，所有表由 Alembic 管理。

ID 约定：

- 数据库内部主键和外键使用 `BIGINT`。
- HTTP JSON 中的实体 ID 序列化为十进制字符串，避免超过 JavaScript `Number.MAX_SAFE_INTEGER` 后产生精度损失。
- TypeScript 统一声明 `type EntityId = string`，不得对实体 ID 做数值运算。
- URL Path 中的 ID 使用十进制字符串形式，例如 `/api/v1/conversations/123`。
- `client_message_id` 不是实体主键，继续使用由前端生成的 UUID，专门承担请求幂等。

### 8.1 所有表的公共字段

所有 PostgreSQL ORM 模型必须继承同一个公共 Mixin，并包含：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `status` | `record_status` enum | `normal` / `deleted`，默认 `normal` |
| `created_at` | timestamptz | 创建时间，非空，默认数据库当前时间 |
| `updated_at` | timestamptz | 最后更新时间，非空，默认数据库当前时间 |

要求：

- `record_status` 使用 PostgreSQL 原生 ENUM，由 Alembic 创建和维护。
- `status` 只表示记录是否被软删除，不承担 Agent 或 Message 的业务状态。
- 所有普通 Repository 查询默认追加 `status=normal`。
- 删除操作统一更新为 `status=deleted`，不得执行物理 `DELETE`。
- 任何更新，包括软删除，都必须同步刷新 `updated_at`。
- 只有显式的内部管理或审计查询可以读取 `status=deleted` 的记录。
- 后续新增的 Todo、Artifact、Sandbox 等表同样必须继承该 Mixin。

### 8.2 users

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT Identity PK | 用户 ID |
| `email` | varchar nullable | 为正式认证预留 |
| `display_name` | varchar | 展示名 |
| `role` | enum | `user` / `admin` |
| `status` | record_status enum | `normal` / `deleted` |
| `created_at` | timestamptz | 创建时间 |
| `updated_at` | timestamptz | 更新时间 |

### 8.3 conversations

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT Identity PK | 对话 ID |
| `user_id` | BIGINT FK | 资源所有者 |
| `title` | varchar | 初始为“新对话” |
| `agent_status` | enum | `idle` / `running` / `failed` |
| `last_error_code` | varchar nullable | 最近一次 Agent Loop 的稳定错误码 |
| `last_error_message` | text nullable | 最近一次 Agent Loop 的脱敏错误信息 |
| `agent_started_at` | timestamptz nullable | 当前或最近一次 Agent Loop 开始时间 |
| `agent_finished_at` | timestamptz nullable | 最近一次 Agent Loop 结束时间 |
| `status` | record_status enum | `normal` / `deleted` |
| `created_at` | timestamptz | 创建时间 |
| `updated_at` | timestamptz | 最后活动时间 |

首条消息提交后，可直接截取并清理首条用户文本作为标题，不额外调用 LLM。

### 8.4 messages

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT Identity PK | 消息 ID |
| `user_id` | BIGINT FK | 冗余保存所有者，用于明确隔离 |
| `conversation_id` | BIGINT FK | 所属对话 |
| `sequence_no` | BIGINT | Conversation 内严格递增的消息顺序 |
| `role` | enum | `user` / `assistant` / `tool` |
| `content` | jsonb nullable | OpenAI Chat Message 兼容内容；Phase 1 使用 JSON string，后续可扩展 content parts |
| `tool_calls` | jsonb nullable | assistant Message 产生的完整 Function Tool Call 数组 |
| `tool_call_id` | varchar nullable | tool Message 所响应的 Tool Call ID |
| `request_message_id` | BIGINT FK nullable | 本 Message 所属 Agent Loop 的触发 user Message |
| `client_message_id` | UUID nullable | 客户端幂等键 |
| `provider_state` | jsonb nullable | 仅服务端使用的 Provider continuation state |
| `metadata` | jsonb | 扩展信息，默认空对象 |
| `status` | record_status enum | `normal` / `deleted` |
| `created_at` | timestamptz | 创建时间 |
| `updated_at` | timestamptz | 更新时间 |

`tool_calls` 使用 OpenAI Chat Completions 的完整 assistant Message 结构，例如：

```json
[
  {
    "id": "call_abc",
    "type": "function",
    "function": {
      "name": "get_weather",
      "arguments": "{\"city\":\"杭州\"}"
    }
  }
]
```

存储规则：

- user Message 的 `request_message_id` 为 `NULL`；本轮生成的所有 assistant/tool Message 都通过 `request_message_id` 指向触发 Agent Loop 的 user Message。
- assistant Message 可以同时包含 `content` 和 `tool_calls`，也可以仅包含其中之一。
- 每个 Tool Call 对应一条 role 为 `tool` 的 Message；其 `tool_call_id` 必须匹配 assistant Message 中的 Tool Call ID。
- Tool Call 不创建独立 PostgreSQL 表，也不引入前端 ToolCall 业务资源。
- 某些兼容 Provider 要求在 Tool Call 后续请求中回传非标准状态。例如 [DeepSeek Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/) 要求保留产生 Tool Call 的 assistant `reasoning_content`。这类协议必需状态保存在 `provider_state`，由对应 Adapter 读写。
- `provider_state` 是服务端私有字段，不得出现在普通 Message API、SSE、日志或前端 Store 中；切换到其他 Provider 时不得盲目转发不匹配的状态。
- 只有 Provider 明确返回且后续协议确实需要的 continuation state 才能持久化。API Key、原始异常堆栈、模型未返回的隐藏推理和无必要的原始响应不得持久化。
- Provider 原始扩展字段只有在确有审计或映射价值时才写入 `metadata`；普通 Message API 默认也不返回内部 `metadata`。
- SSE delta 不写入本表。只有聚合和校验完成的 assistant Message、执行完成或明确失败的 Tool Message 才能持久化。

约束和索引：

- `conversations(user_id, status, updated_at desc)`。
- `messages(conversation_id, sequence_no)` 唯一。
- `messages(user_id, conversation_id, status, sequence_no)`。
- `messages(user_id, conversation_id, request_message_id, sequence_no)`。
- `messages(user_id, conversation_id, client_message_id)` 在 `client_message_id` 非空时唯一。
- role 为 `tool` 时，`messages(conversation_id, tool_call_id)` 唯一，保证一个 Tool Call 只持久化一个 Tool Message。
- user Message 必须有非空 `content` 和 `client_message_id`，且不得设置 `tool_calls`、`tool_call_id`、`request_message_id` 或 `provider_state`。
- assistant Message 必须设置 `request_message_id`，不得设置 `client_message_id` 或 `tool_call_id`，并且 `content`、`tool_calls` 至少一个非空；只有 assistant Message 可以设置 `provider_state`。
- tool Message 必须设置 `request_message_id`、`tool_call_id` 和 `content`，不得设置 `client_message_id`、`tool_calls` 或 `provider_state`。
- `request_message_id` 必须指向同一 Conversation 内 role 为 `user` 的 Message；该跨行角色约束由 Service 在事务中校验。
- 创建消息时使用 `SELECT ... FOR UPDATE` 锁定 Conversation；只有 `agent_status != running` 才能开始新的 Agent Loop。
- `sequence_no` 在持有 Conversation 行锁时分配，任何读取上下文和消息列表都按 `sequence_no` 排序，不依赖时间戳决定先后。
- API 不提供重新生成接口；相同 `client_message_id` 的重复请求不得再次执行 Agent Loop。

## 9. Agent Loop

### 9.1 Phase 1 LangChain Agent

Phase 1 使用 `langchain.agents.create_agent` 构建支持多轮 Function Tool Call 的标准 Agent。`create_agent` 生成的 Agent 由 LangGraph runtime 执行，但应用不直接编写 `StateGraph`、模型节点或 Tool 路由边。标准循环为：

```text
Agent Runner
  → load conversation context
  → create_agent(model, tools, system_prompt, middleware)
  → call model
  → [has tool_calls?]
      ├─ yes → persist complete assistant Message
      │          → validate and execute Tools
      │          → persist Tool Messages
      │          → call model
      └─ no  → persist final assistant Message and finish
```

一个 Agent Loop 内允许 LangChain Agent 多次经过 `call model → execute Tools`。应用通过 Middleware 和 Runner 控制数据库持久化、Tool 执行约束、Redis 事件和错误映射；不得把 LangChain/LangGraph 内部事件格式、状态对象或技术执行 ID 直接作为 HTTP、SSE 或前端领域协议。

Phase 1 不启用 LangGraph Checkpointer 和 Store。每次 Agent Loop 开始时从 PostgreSQL 构造初始 Agent State；同一 Agent Loop 内的后续模型调用使用 LangChain Agent 当前的内存 State。Conversation 和 Message 仍以 PostgreSQL 为事实来源，Redis 只保存临时 SSE 事件。Phase 1 不依赖 LangGraph Thread，也不创建新的 Run、Execution 或 Checkpoint 业务模型。

Agent 上下文从 PostgreSQL 中 `status=normal` 的完整 Message 构建，并严格按 `sequence_no` 排序。assistant Message 的 `tool_calls` 和匹配的 tool Message 必须成对保留，不能为了截断上下文而留下悬空 Tool Call。服务端通过 `create_agent` 的 `system_prompt` 注入应用 System Prompt，不把它作为用户可见 Message 持久化。

Phase 1 至少包含以下内部 Middleware 职责：

- **Message Persistence Middleware**：在一次模型调用形成完整 `AIMessage` 后、执行 Tool 或进入下一次模型调用前，持久化完整 assistant Message；最终 assistant Message 与 Conversation `idle` 状态在同一事务提交。
- **Tool Execution Middleware**：在 Tool 真正执行前后发布生命周期事件，并确保 Tool Result 在返回 Agent State 前已经作为 tool Message 持久化。
- **Limit Middleware**：限制一次 Agent Loop 的模型调用次数和 Tool Call 总数，并把达到限制映射为应用稳定错误码。可以复用 LangChain 内置 Middleware，但应用错误码和错误响应不得依赖 LangChain 的异常文本。

Middleware 的执行顺序属于应用契约，必须由集成测试固定。Agent Runner 负责整个 Agent Loop 的开始、成功完成、致命失败和终态修复，不把这些职责交给 Provider SDK。

Middleware 不得绕过 Runner 独立调用 `BaseAgentEventSink` 或 Redis。Middleware 通过 LangChain Runtime Stream Writer 产生应用内部类型化事件；Runner 按 `astream(version="v2")` 的到达顺序，把 `messages`、`custom` 和终态事件统一转换并调用 `BaseAgentEventSink`，Redis Adapter 再写入同一个 Redis Stream，从而保证 token delta、`harness.message.persisted`、Tool 生命周期和 `[DONE]` 的顺序。

### 9.2 Tool 抽象与执行

所有 Tool 必须显式注册到应用 Tool Registry，再转换为传给 `create_agent` 的 LangChain `BaseTool`；不允许模型通过名称导入任意 Python 对象。每个 Tool 至少声明：

- 稳定且唯一的 `name`。
- 面向模型的 `description`。
- 使用 Pydantic 定义的参数模型，并导出为 JSON Schema。
- 异步执行函数。
- Tool Result 的序列化规则。
- 超时、最大输出大小和是否包含副作用等元数据。

执行约束：

- `create_agent` 的 Runtime Context 注入 `user_id`、`conversation_id` 和 `request_message_id`；Tool Executor 只从该服务端上下文读取资源归属，不得信任模型参数中的资源归属 ID。
- 每次调用前必须完成参数 JSON 聚合和 Pydantic 校验，禁止对参数或结果使用 `eval`。
- Phase 1 即使一个 assistant Message 产生多个 Tool Call，也必须由 Tool Execution Middleware 和顺序执行协调器按照 `tool_calls` 数组顺序进入 Tool Executor，暂不并行执行 Tool 函数。不得仅依赖 Provider 的 `parallel_tool_calls=false`，因为并非所有兼容 Provider 都支持该参数。
- Tool 开始前发送 `harness.tool.started`；成功或可恢复失败后持久化一条 tool Message，再发送 `harness.tool.completed` 或 `harness.tool.failed`。
- 可恢复的 Tool 错误以结构化、脱敏的 Tool Result 返回模型，由模型决定是否重试或换用其他方案；基础设施错误或达到循环上限时终止 Agent Loop。
- 未来具有外部副作用的 Tool 必须以 `tool_call_id` 作为幂等键；Phase 1 不提前实现具体业务副作用。
- 生产配置中 Phase 1 不注册业务 Tool。自动化测试通过测试专用 Fake LangChain Tool 验证多轮调用，Fake Tool 不进入生产 Registry。

### 9.3 Provider 抽象

应用层定义 Provider-neutral 的 LangChain Chat Model Adapter。Provider Adapter 不拥有独立的 Agent Loop，也不向业务层暴露 Provider SDK 的自定义流式接口。Adapter 至少负责创建 `BaseChatModel`、恢复 Provider 私有消息状态和从完整 `AIMessage` 提取需要持久化的 Provider State：

```python
class BaseChatModelAdapter(ABC):
    @abstractmethod
    def create_model(
        self,
        config: ProviderConfig,
    ) -> BaseChatModel:
        ...

    @abstractmethod
    def restore_message(
        self,
        message: PersistedMessage,
    ) -> BaseMessage:
        ...

    @abstractmethod
    def extract_provider_state(
        self,
        message: AIMessage,
    ) -> dict[str, Any] | None:
        ...
```

Agent Factory 把 `BaseChatModelAdapter.create_model()` 返回的 `BaseChatModel` 交给 `create_agent`。数据库 Message 通过 Adapter/Context Builder 转换为 LangChain `HumanMessage`、`AIMessage` 和 `ToolMessage`；业务层不得处理 Provider SDK 的原始响应对象。简单的跨模块复用通过包级 `__init__.py` 导出；只有存在可替换实现的运行时边界才定义显式 `Base` 抽象基类，不使用 `typing.Protocol` 或隐式鸭子类型充当应用接口。

Agent Runner 使用 LangChain Agent 的 `astream()` 消费流：

- `messages` 模式提供 `AIMessageChunk` 和模型调用元数据，用于生成文本 delta、Tool Call delta、finish reason 和 usage 对应的标准 `chat.completion.chunk`。
- `updates` 模式提供完整 Agent 步骤更新，用于一致性校验和可观测性；数据库持久化时机仍由 Middleware 保证，不得依赖 SSE 消费者恰好及时处理该事件。
- Middleware 和 Tool 使用 Runtime Stream Writer 向 `custom` 模式发送应用内部类型化事件；只有 Runner 可以把它们转换为本规范定义的 `harness.*` 事件并写入 Redis。

Phase 1 只注册：

```text
openai_chat_completions
```

该 Adapter 通过 `langchain-openai` 创建调用 OpenAI-compatible `/chat/completions` 的 `BaseChatModel`，可通过不同 `base_url` 连接 OpenAI、DeepSeek、Qwen 等兼容服务。LangChain `AIMessageChunk` 和 `AIMessage` 是 Agent 内部的 Provider-neutral 消息边界；SSE Serializer 再生成标准 `chat.completion.chunk`，不得把 LangChain 对象或上游响应对象直接传给前端。

选择 Chat Completions 作为 Phase 1 基线是兼容性决策，不表示应用领域模型依赖 OpenAI：

- 不假设所有 OpenAI-compatible Provider 都实现 `/responses`。
- 不假设不同 Provider 对 `strict`、`parallel_tool_calls`、reasoning 字段或其他可选参数的支持一致。
- Adapter 只发送目标 Provider 明确支持的参数；应用自己的 Pydantic 校验始终是 Tool 参数的最终校验。
- Provider 必须声明 streaming、Function Tool Call 等能力；Phase 1 启动或首次调用时发现必要能力缺失，应返回稳定的配置错误。
- Provider Adapter 的 `restore_message` 和 `extract_provider_state` 负责保存及恢复协议必需的 continuation state。例如 DeepSeek 的 `reasoning_content` 可以进入发往 DeepSeek 的 LangChain Message 私有字段，但不得进入标准 OpenAI chunk 或前端。

`llm` 配置段至少包含 `provider`、`compatibility_profile`、`model`、`base_url`、
`api_key`、`request_timeout_seconds` 和 `max_retries`。

后续原生 OpenAI Responses、Anthropic Messages 和 Gemini `generateContent` 通过新增 `BaseChatModelAdapter` 实现，不改变 LangChain Agent Factory、PostgreSQL Message 结构和浏览器 SSE 协议。

### 9.4 Agent Loop 执行顺序

1. API 校验当前用户对 Conversation 的所有权，并使用 `SELECT ... FOR UPDATE` 锁定该 Conversation。
2. 根据 `client_message_id` 检查幂等性；相同请求直接返回原 Conversation 和 Message，不再次启动 Agent Loop。
3. 如果这不是重复请求且 `agent_status=running`，返回 `409`，不创建新消息。
4. 在数据库事务中分配下一个 `sequence_no` 并创建 user Message。
5. 把 Conversation 更新为 `agent_status=running`，清空上一次错误，然后提交事务。
6. 清理该 Conversation 上一次遗留的 Redis Stream，并调用 `TaskRegistry.start(conversation_id, request_message_id)`。
7. API 返回 `202 Accepted`，响应中只有 Conversation 和刚创建的用户 Message。
8. Agent 协程写入 `harness.loop.started`，从 PostgreSQL 加载完整上下文，通过 Provider Adapter 创建 `BaseChatModel`，并从当前 Registry 构造 LangChain Tools。
9. Agent Factory 使用模型、Tools、System Prompt 和应用 Middleware 调用 `create_agent`；Runner 通过 `agent.astream(..., stream_mode=["messages", "updates", "custom"], version="v2")` 运行本轮 Agent。
10. Runner 把 `messages` 流中的 `AIMessageChunk` 转换为标准 `chat.completion.chunk` 并先调用 `BaseAgentEventSink`；Redis Adapter 将其 `XADD` 到 Redis，同时 Runner 在内存中按 Completion ID 聚合当前 assistant Message。Provider 私有字段不得进入浏览器事件。
11. 当前模型调用结束后，Message Persistence Middleware 校验完整 `AIMessage`，提取 `provider_state` 并形成数据库 assistant Message：
    - 如果包含 `tool_calls`，在事务中分配 `sequence_no`、持久化 assistant Message，提交后通过 Runtime Stream Writer 发出内部 `message.persisted` 事件，然后才允许 Tool 执行；Runner 将该事件转换为 `harness.message.persisted` 并交给 `BaseAgentEventSink`。
    - 如果不包含 `tool_calls`，它就是最终 assistant Message；在同一事务中持久化该 Message 并把 Conversation 恢复为 `idle`。
12. Tool Execution Middleware 对 assistant Message 中的 Tool Call 按数组顺序执行：
    - 等待顺序执行协调器允许当前 `tool_call_id` 进入 Tool Executor。
    - 写入 `harness.tool.started`。
    - 聚合并校验 arguments，调用 Tool Executor。
    - 无论成功还是可恢复失败，都在事务中持久化一条匹配 `tool_call_id` 的 tool Message。
    - 提交后通过 Runtime Stream Writer 依次发出内部 `message.persisted` 和 `tool.completed` 或 `tool.failed` 事件，Runner 将其转换为对应 `harness.*` 事件并交给 `BaseAgentEventSink`；最后把对应 LangChain `ToolMessage` 返回 Agent State。
13. 所有 Tool Message 持久化并进入 Agent State 后，LangChain Agent 自动再次调用模型，重复步骤 10–12，直到产生无 Tool Call 的最终 assistant Message 或达到循环限制。
14. 步骤 11 中最终 assistant Message 与 Conversation `agent_status=idle` 的事务提交后，Runner 依次写入 `harness.message.persisted`、`harness.loop.completed`、唯一的 `data: [DONE]`，然后让 SSE 在事件消费完毕后关闭。
15. Agent Loop 遇到致命错误时，Runner 保留此前已经完成的 assistant/tool Message，不持久化当前尚未完成的 assistant delta；对任何已持久化但尚无结果的 Tool Call 补写 `tool_not_executed` 或 `tool_result_unknown` 等脱敏终止 Tool Message，然后把 Conversation 更新为 `failed`，写入 `harness.loop.failed`。

`failed` 只表示该 Conversation 最近一次 Agent Loop 失败，不表示 Conversation 永久不可用。下一条合法用户消息可以把它重新置为 `running`。

### 9.5 后续 Agent 能力的扩展边界

后续 Permission Mode、Hook、Memory 和上下文压缩优先扩展 `create_agent` 的 Middleware、Runtime Context、Checkpointer 和 Store，不因为这些横切能力重写标准 Agent Loop：

- **Permission Mode**：应用定义稳定的 `PermissionPolicy`，在模型调用前过滤可见 Tool，并在 Tool 真正执行前再次返回 `allow`、`deny` 或 `require_approval`。需要用户确认时使用 Human-in-the-loop Middleware 和 LangGraph interrupt。该阶段必须同时设计审批/恢复 API 和持久化 Checkpointer；内部 Checkpointer `thread_id` 使用 Conversation ID，不得创建前端可见的 Run 模型。
- **Hook 系统**：应用定义自己的 `HookRegistry` 和 Hook 数据模型，再由 Adapter 映射到 `before_agent`、`before_model`、`after_model`、`wrap_model_call`、`wrap_tool_call`、`after_agent` 等 Middleware 生命周期。业务 Hook 不直接继承 LangChain Middleware，避免框架升级成为外部插件契约。
- **Memory 系统**：PostgreSQL Message 继续作为单个 Conversation 的完整事实历史；LangGraph Checkpointer 只保存可恢复的 Agent 工作状态；跨 Conversation 的用户长期记忆按 `user_id` 存入独立 Memory Repository/Store。三者不得混为同一份数据。
- **上下文压缩**：可以复用 LangChain Summarization Middleware 的触发与总结能力，但不得覆盖或软删除原始 Message。压缩结果作为派生的 Conversation Context Summary/Snapshot 持久化；模型上下文由摘要、摘要之后的完整消息和当前输入组合而成。

只有出现多 Agent 协作、Plan/Execute/Review 显式阶段、条件分支、并行子图或非 Tool 类型的工作流节点时，才在外层增加自定义 `StateGraph`。届时现有 `create_agent` 可以作为图中的节点或子图继续复用，不把标准 Tool Loop 重新手写一遍。

Phase 1 不引入 `langgraph-checkpoint-postgres`。未来启用 PostgreSQL Checkpointer 前必须新增 ADR：默认把 Checkpointer 自动创建的表视为框架管理的基础设施表，明确它们是否作为第 8.1 节公共 ORM 字段要求的例外；如果不允许例外，则实现符合项目表结构要求的自定义 Checkpointer。

## 10. SSE 协议

### 10.1 为什么拆分发送和订阅

消息发送使用普通 HTTP，事件订阅使用 GET SSE：

```text
POST message → Conversation 进入 running
GET events   → 订阅该 Conversation
```

这样浏览器刷新后可以重新创建 EventSource，而不会重复提交用户消息或重新启动 Agent。

### 10.2 Redis Stream

每个 Conversation 使用一个临时 Key。每次开始新的 Agent Loop 前清理上一次的 Stream：

```text
conversation:{conversation_id}:events
```

要求：

- Redis Stream ID 直接作为 SSE `id`。
- Redis 每条记录至少保存事件种类和待发送的 `data`；重放时必须生成与首次发送语义相同的 SSE。
- 每次 `XADD` 后刷新 Key TTL。
- 默认事件 TTL 为 24 小时，可通过配置调整。
- 使用近似 `MAXLEN` 控制单个 Conversation 当前 Agent Loop 的最大事件数。
- 流式事件正文不得包含模型 API Key、数据库 DSN 或内部异常堆栈。

### 10.3 AI Message 事件

OpenAI 的 Chat Completions SSE 描述的是一次模型调用，而一个 Agent Loop 可能包含多次模型调用和本地 Tool 执行。因此，本接口是一个 Agent Loop 级 SSE：

- 每一条 AI Message 增量的 `data` 必须是标准 OpenAI `chat.completion.chunk` JSON。
- 不同模型调用使用不同的 JSON `id`，前端据此区分一个 Agent Loop 内的多个 assistant Message。
- 中间模型调用以 `finish_reason=tool_calls` 结束，但不发送 `[DONE]`。
- 最终模型调用以 `finish_reason=stop` 等非 Tool Call 原因结束。
- 整个 Agent Loop 成功完成后只发送一次 `data: [DONE]`。
- OpenAI chunk 中不得加入 `conversation_id`、`request_message_id` 或自定义顶层字段。
- `reasoning_content` 等 Provider 私有 delta 不得塞入标准 chunk。Adapter 可以仅在服务端聚合协议必需的 `provider_state`；Phase 1 前端不展示原始 reasoning。
- SSE `id` 是 Redis Stream 游标；JSON 内的 `id` 是 Completion ID，二者用途不同且不得互相替代。
- Phase 1 固定 `n=1`，因此每个 chunk 只包含 `choices[0]`。

文本增量示例：

```text
id: 1721908800000-0
data: {"id":"chatcmpl_harness_01","object":"chat.completion.chunk","created":1784971200,"model":"deepseek-v4-pro","choices":[{"index":0,"delta":{"role":"assistant","content":"你好"},"finish_reason":null}]}

```

Tool Call 参数增量同样使用标准 `delta.tool_calls[]`：

```text
id: 1721908800010-0
data: {"id":"chatcmpl_harness_01","object":"chat.completion.chunk","created":1784971200,"model":"deepseek-v4-pro","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_abc","type":"function","function":{"name":"get_weather","arguments":"{\"city\":\"杭"}}]},"finish_reason":null}]}

```

Provider Adapter 必须为一次模型调用生成稳定的 Completion ID。上游 Provider 如果提供可用 ID，可将其保存在 Message `metadata` 中；浏览器协议不得依赖 Provider ID 的具体格式。

### 10.4 Harness 应用事件

Tool 执行和整个 Agent Loop 生命周期不属于 OpenAI 单次 Chat Completion 协议，使用带命名空间的 SSE `event`：

| 事件 | data | 说明 |
| --- | --- | --- |
| `harness.loop.started` | request_message_id、provider、model | Conversation 的 Agent Loop 开始 |
| `harness.message.persisted` | request_message_id、completion_id/tool_call_id、message | 一条完整 assistant/tool Message 已持久化 |
| `harness.tool.started` | request_message_id、tool_call_id、name | Tool 开始执行 |
| `harness.tool.completed` | request_message_id、tool_call_id、message_id | Tool 成功且 Tool Message 已持久化 |
| `harness.tool.failed` | request_message_id、tool_call_id、message_id、code、message | Tool 可恢复失败；错误 Tool Message 已持久化，Agent Loop 可以继续 |
| `harness.loop.completed` | request_message_id、final_message_id | 最终 assistant Message 已持久化，Conversation 恢复为 `idle` |
| `harness.loop.failed` | request_message_id、code、message | Agent Loop 致命失败，Conversation 进入 `failed` |
| `harness.stream.reset` | reason | 游标或临时流已不可用，要求客户端通过 HTTP 重新同步 |

Harness 事件统一使用以下 JSON 信封：

```json
{
  "schema_version": 1,
  "conversation_id": "123",
  "request_message_id": "456",
  "type": "harness.tool.started",
  "created_at": "2026-07-25T12:00:00Z",
  "data": {
    "tool_call_id": "call_abc",
    "name": "get_weather"
  }
}
```

SSE 示例：

```text
id: 1721908800020-0
event: harness.tool.started
data: {"schema_version":1,"conversation_id":"123","request_message_id":"456","type":"harness.tool.started","created_at":"2026-07-25T12:00:00Z","data":{"tool_call_id":"call_abc","name":"get_weather"}}

```

普通 OpenAI chunk 不设置自定义 `event` 名称，使用 EventSource 默认的 `message` 事件；Harness 事件必须显式设置 `event: harness.*`。标准 OpenAI 消费者可以只处理默认 message 事件，应用前端同时监听所需的 Harness 事件。

### 10.5 续接规则

SSE 接口从查询参数 `after` 和 `Last-Event-ID` 请求头收集合法游标：

- 如果两者同时存在，服务器选择更新的合法 Redis Stream ID。
- 如果只有一个合法值，使用该值。
- 如果都不存在，使用 Redis 起始 ID `0-0`。

浏览器行为：

- 每消费一个有效事件，就保存 `event.lastEventId`。
- 自动断线重连时，原生 EventSource 使用 `Last-Event-ID`。
- 页面刷新后，先从 `sessionStorage` 恢复临时响应，再让新 EventSource 使用 `?after=<saved cursor>`。
- 如果没有有效的本地快照，则使用 `after=0-0` 从当前 Conversation Stream 的开头重建临时响应。
- `POST message` 成功后，把该 Conversation 的游标重置为 `0-0`。
- reducer 按事件 ID 幂等处理。
- 如果收到 `harness.stream.reset`，关闭当前 EventSource，通过普通 HTTP 重新获取 Conversation 和 Message 状态。
- 如果收到 `data: [DONE]`，确认已处理 `harness.loop.completed`，同步持久化 Message 后正常关闭本轮连接。

服务端行为：

- 先校验 Conversation 的 `user_id`，再读取 Redis。
- 使用阻塞 `XREAD`，但阻塞时间小于心跳周期。
- 空闲时输出 SSE comment heartbeat，例如 `: ping`。
- Conversation 的 `agent_status` 已不是 `running`，且当前连接已消费完全部事件后，正常关闭连接。
- 当前游标早于 Redis 中最早可用事件，或 Redis Stream 在本轮运行期间异常丢失时，发送一次 `harness.stream.reset` 后关闭连接。
- Conversation 的 `agent_status` 已不是 `running`，但 Redis Stream 已不存在时，发送一次 `harness.stream.reset` 后关闭连接。
- 客户端断开只结束该 SSE 生成器，不影响 Agent Task。

### 10.6 一致性语义

- 事件交付语义：至少一次。
- 客户端展示语义：通过事件 ID 去重后等效一次。
- PostgreSQL：Conversation 状态和所有完整 user/assistant/tool Message 的事实来源。
- Redis：尚未形成完整 Message 的 delta，以及已持久化 Message 和 Agent Loop 生命周期通知的临时来源。
- assistant/tool Message 每完成一条就持久化，不要求等到整个 Agent Loop 成功；Tool 已经执行后，其 Tool Message 不得因后续模型失败而回滚或删除。
- 当前模型调用失败时，只有尚未完成的 assistant delta 不进入 PostgreSQL；此前完整 Message 仍可通过 HTTP 恢复。
- Redis 事件过期后，如果 Conversation 已不是 `running`，客户端直接使用 PostgreSQL 中的 Message。
- 后端进程重启后，将遗留的 `running` Conversation 标记为 `failed`，不尝试从 Redis 恢复执行。

## 11. HTTP API

所有 JSON API 使用 `/api/v1` 前缀。FastAPI 文档也必须位于 `/api/*` 下：

- Swagger UI：`/api/docs`
- OpenAPI JSON：`/api/openapi.json`

### 11.1 System

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/bootstrap` | 当前用户、前端所需配置 |
| GET | `/api/v1/health/live` | 进程存活 |
| GET | `/api/v1/health/ready` | PostgreSQL、Redis 就绪 |

### 11.2 Conversations

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/conversations` | 游标分页获取当前用户对话 |
| POST | `/api/v1/conversations` | 创建新对话 |
| GET | `/api/v1/conversations/{id}` | 对话详情和当前 `agent_status` |
| PATCH | `/api/v1/conversations/{id}` | 修改标题 |
| DELETE | `/api/v1/conversations/{id}` | 将 Conversation 的 `status` 更新为 `deleted` |
| GET | `/api/v1/conversations/{id}/messages` | 按 `sequence_no` 游标分页获取 user/assistant/tool Message |
| GET | `/api/v1/conversations/{id}/events` | 当前 Agent Loop 的 SSE，支持 `after` |

### 11.3 Messages

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/conversations/{id}/messages` | 创建 user Message 并启动 Agent Loop；运行期间可以依次产生多个 assistant/tool Message |

删除 Conversation 时：

- 如果 `agent_status=running`，返回 `409`。
- 在同一个数据库事务中，将 Conversation 及其 Message 的 `status` 更新为 `deleted`。
- 同步刷新所有被更新记录的 `updated_at`。
- 默认列表、详情和 SSE 接口都把已删除资源视为不存在并返回 `404`。

发送消息请求：

```json
{
  "content": "你好",
  "client_message_id": "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8"
}
```

成功响应：

```json
{
  "conversation": {
    "id": "123",
    "status": "normal",
    "agent_status": "running",
    "events_url": "/api/v1/conversations/123/events"
  },
  "user_message": {
    "id": "456",
    "role": "user",
    "content": "你好",
    "status": "normal"
  }
}
```

状态码：

- `202`：消息已创建，Conversation 的 Agent Loop 已启动。
- `404`：Conversation 不属于当前用户或不存在。
- `409`：该 Conversation 已有正在运行的 Agent Loop。
- `422`：消息为空、过长或请求结构无效。
- `429`：超过用户活动 Agent Loop 配额。

## 12. SPA 与后端集成

### 12.1 开发环境

- Vite 提供前端 HMR。
- Vite 将 `/api` 代理到 FastAPI。
- PostgreSQL 和 Redis 由 Docker Compose 提供。
- Phase 1 的 Compose 不启动 MinIO 或 OpenSandbox。

### 12.2 生产构建

使用多阶段 Dockerfile：

1. Node 阶段安装前端锁定依赖并执行 `pnpm build`。
2. Python 阶段安装后端锁定依赖。
3. 将前端 `dist` 复制到后端静态目录。
4. 最终只生成一个应用镜像。

Phase 1 启动命令必须保持单进程，例如 Uvicorn `workers=1`；不得通过增加 Uvicorn workers 或 Kubernetes replicas 横向扩展 Agent 执行。

路由顺序必须保证：

1. `/api/*` 先由 FastAPI API Router 处理。
2. 已存在的静态资源由 StaticFiles 返回。
3. 其他非 `/api/*` GET 路径返回 `index.html`。
4. 未匹配的 `/api/*` 必须返回 JSON `404`，不得回退到 SPA。

## 13. 配置

应用使用 YAML 配置文件，并由 Pydantic Settings 在启动时完成强类型解析和校验。根节点固定为
`application`、`database`、`redis`、`logging`、`llm`、`agent`、`tool`、`sse` 八个分组；
字段采用 snake_case。默认从仓库工作目录读取 `backend/config.yaml`，可通过 `PILOT_CONFIG_FILE`
指定其他文件。

部署环境可以使用 `PILOT_<分组>__<字段>` 覆盖单个 YAML 值，例如
`PILOT_LLM__API_KEY`，环境变量优先级高于 YAML。

要求：

- 提供不含真实密钥的 `backend/config.example.yaml`，本地 `backend/config.yaml` 不提交。
- Secret 不得出现在日志、API 响应或 SSE data。
- 启动时校验必填配置。
- Phase 1 的 `LLM_PROVIDER` 固定为 `openai_chat_completions`；`LLM_COMPATIBILITY_PROFILE` 至少支持 `openai`、`deepseek`、`qwen` 和保守的 `custom`，不得仅凭 `base_url` 猜测 Provider 行为。
- compatibility profile 决定可发送的可选参数、Tool Call/reasoning 字段映射和 `provider_state` 处理；`custom` 默认只使用 Chat Completions 的公共子集。
- `logging` 配置日志级别、格式、日期格式、按级别的控制台颜色，以及 `console` / `file`
  输出目标；文件输出必须支持大小轮转，且不得在 Agent/HTTP 协程中直接执行文件 I/O。
- 配置类按 Application、Database、Redis、Logging、LLM、Agent、Tool、SSE 分组。
- Phase 1 的配置文件不出现 S3 或 OpenSandbox 配置项。

## 14. 错误处理

普通 HTTP 错误使用统一结构：

```json
{
  "error": {
    "code": "conversation_agent_busy",
    "message": "This conversation already has a running agent loop.",
    "request_id": "..."
  }
}
```

要求：

- 错误码稳定，展示文案可调整。
- API 返回 `request_id`。
- Provider 原始异常不得直接返回浏览器。
- Tool 参数校验或执行失败时，优先形成脱敏的错误 Tool Message，并通过 `harness.tool.failed` 通知；该事件不等于整个 Agent Loop 失败。
- Agent 启动后的致命错误通过 `harness.loop.failed` SSE 事件表达，并更新 Conversation；此前完整的 assistant/tool Message 保留，当前未完成的临时 assistant delta 不创建 Message。
- 达到模型调用次数、Tool Call 次数、Tool 超时或 Tool 输出大小限制时，使用稳定错误码终止 Agent Loop。
- Redis 短暂故障时不得把尚未持久化的流式文本假装为已完成消息。

## 15. 安全基线

Phase 1 至少满足：

- 所有资源查询按当前 `user_id` 过滤。
- 模型输出 Markdown 在渲染前经过 DOMPurify。
- 禁止模型输出直接执行任意 HTML script。
- 请求正文和消息长度有限制。
- API Key 仅从服务端配置读取。
- Tool 只能来自显式 Registry；Tool 名称不得映射为动态 import、`eval`、任意命令或任意代码执行。
- Tool 参数必须经过 Pydantic 校验，Tool Result 必须经过大小限制和敏感信息过滤后才能发给模型或浏览器。
- 模型不得通过 Tool 参数覆盖服务端注入的 `user_id`、`conversation_id` 或资源归属。
- `provider_state` 按敏感服务端数据处理，不进入浏览器、普通 API、日志或错误响应，并随 Message 软删除和后续数据保留策略管理。
- 日志默认不记录完整消息正文和模型响应。
- SSE 禁止缓存：`Cache-Control: no-cache`。
- 反向代理部署说明必须要求关闭 SSE buffering。
- 同源 Cookie 认证方案接入后，写操作需要 CSRF 防护；Phase 1 开发身份不被描述为生产认证。

## 16. 并发和资源限制

Phase 1：

- 同一 Conversation 同时最多一个 Agent Loop。
- 每个用户同时处于 `agent_status=running` 的 Conversation 数量通过配置限制。
- 每个 Agent Loop 的模型调用次数和 Tool Call 总数都有硬上限。
- Phase 1 的多个 Tool Call 按 assistant Message 中的顺序执行，不并行执行。
- 每个 Tool 有执行超时和最大输出大小；超过限制按 Tool 或 Agent Loop 错误处理。
- 每个 Conversation 的临时 Redis Stream 设 TTL 和 MAXLEN。
- Agent Runner 可以合并过细的 token delta，再按短时间窗口或大小阈值生成合法 `chat.completion.chunk` 写入 Redis，避免“一 token 一事件”。
- SSE 连接数应纳入部署容量估算。
- 对话消息按游标分页，不一次加载全部历史。
- Agent 上下文使用可配置的最近消息数量，不直接加载全部历史；截断边界不得拆散 assistant Tool Call 与对应 Tool Message。
- Markdown 增量渲染应节流，避免每个 token 触发完整 DOM 重建。

## 17. 测试要求

### 17.1 后端

必须覆盖：

- Conversation CRUD 和游标分页。
- 所有 ORM 模型都包含公共 `status`、`created_at` 和 `updated_at` 字段。
- Repository 默认排除 `status=deleted` 的记录。
- 删除 Conversation 会在同一事务中软删除其 Message，并刷新 `updated_at`。
- 其他用户访问资源返回 `404`。
- `client_message_id` 幂等。
- Conversation 行锁与 `agent_status` 对并发 Agent Loop 的约束。
- 一条 user Message 最多触发一次 Agent Loop，但该 Agent Loop 可以产生多个 assistant/tool Message。
- Message `sequence_no` 在 Conversation 内唯一且严格递增，消息读取不依赖时间戳排序。
- assistant Message 的分片 Tool Call arguments 能按 `index` 正确聚合并持久化为完整 `tool_calls`。
- Provider 私有 reasoning delta 不污染标准 OpenAI chunk；Tool Call 所必需的 continuation state 能写入并从服务端私有 `provider_state` 恢复。
- Message API、SSE、日志和前端 Store 均不暴露 `provider_state`。
- `openai`、`deepseek`、`qwen` 和 `custom` compatibility profile 只发送各自允许的参数，不能仅凭 Base URL 猜测。
- 一个 assistant Message 中的多个 Tool Call 按顺序执行，并各自产生唯一的 tool Message。
- Message Persistence Middleware 总是在 Tool 执行或下一次模型调用前提交完整 assistant Message。
- Tool Execution Middleware 总是在把 `ToolMessage` 返回 Agent State 前提交对应数据库 tool Message。
- Middleware 顺序变化会导致集成测试失败，LangChain/LangGraph 升级不得静默改变落库和事件时序。
- Middleware、Tool 和 Provider Adapter 不直接调用 Redis 或 `BaseAgentEventSink`；同一 Agent Loop 的全部 SSE 事件只由 Runner 单点有序提交给 `BaseAgentEventSink`，Redis Adapter 是唯一执行实际 `XADD` 的实现。
- `request_message_id` 能把同一 Agent Loop 产生的全部 assistant/tool Message 关联到触发 user Message。
- Tool 参数经过 Pydantic 校验；未知 Tool、非法参数、超时和超大输出产生稳定且脱敏的错误。
- 可恢复 Tool 失败产生 `harness.tool.failed` 和错误 Tool Message 后，模型仍可继续调用。
- 达到模型调用次数或 Tool Call 总数限制时，Agent Loop 进入 `failed`。
- Agent Loop 运行期间 PostgreSQL 中不存在流式占位 assistant Message。
- Agent Task 不随发送消息请求结束而取消。
- 默认 message SSE 的 `data` 满足 OpenAI `chat.completion.chunk` Schema，且不包含应用自定义顶层字段。
- `delta.tool_calls[]`、`finish_reason=tool_calls`、最终 finish reason 和唯一 `[DONE]` 的顺序正确。
- Harness SSE 事件包含合法 `id`、`event: harness.*` 和 JSON `data`。
- SSE Redis 游标 ID 与 JSON Completion ID 被独立处理。
- 断开 SSE 后 Agent 继续写 Redis。
- 使用 `after` 重连只获取后续事件。
- 重复事件不会造成 assistant/tool Message 或 Tool 展示状态重复。
- 每个完整的中间 assistant/tool Message 都在下一次模型调用前可从 PostgreSQL 读取。
- Agent 成功后最终 assistant Message 和 Conversation `idle` 状态原子持久化。
- Agent 致命异常后的 `harness.loop.failed` 和 Conversation `failed` 状态；此前完整 Message 保留，当前未完成 assistant delta 不持久化。
- Agent Loop 进入终态前，会为所有已持久化 Tool Call 形成唯一 Tool Message；致命错误使用脱敏的终止 Tool Message 补齐。
- Fake Streaming `BaseChatModel` + Fake LangChain Tool 覆盖至少两次模型调用、一次 Tool 执行和一次私有 continuation state 回传，不访问真实外部 API。
- 应用启动时清理遗留的 `agent_status=running` Conversation，并为缺失结果的 Tool Call 补写 `server_restarted` 终止 Tool Message。
- `/api/*` 的 404 不返回 `index.html`。

LLM 测试使用 Fake Streaming `BaseChatModel` 和 Fake `BaseChatModelAdapter` 实现，不访问真实外部 API。

### 17.2 前端

必须覆盖：

- 创建和切换对话。
- 发送消息后立即显示用户消息。
- 按 Completion ID 聚合多个 assistant Message 的文本增量。
- 按 Tool Call `index` 聚合分片的名称和 arguments。
- `finish_reason=tool_calls` 不会结束整个 Agent Loop。
- `harness.message.persisted` 会把临时 assistant/tool 展示替换为正式 Message。
- Tool 卡片正确显示 started、completed 和 failed。
- 按事件 ID 去重。
- 页面刷新后使用保存的游标恢复。
- Agent Loop 完成和 `[DONE]` 后用正式 Message 同步全部临时展示。
- `harness.stream.reset` 后重新同步。
- 错误状态可见且输入框恢复可用。

### 17.3 端到端验收

使用可控的 Fake Streaming `BaseChatModel`：

1. 创建对话。
2. 发送消息。
3. 第一轮模型流式产生分片的 Function Tool Call。
4. 聚合并持久化包含 `tool_calls` 的完整 assistant Message。
5. Fake Tool 执行并持久化对应 tool Message。
6. 第二轮模型开始流式产生最终 assistant 文本。
7. 接收前若干个 chunk 后刷新页面。
8. 从最后 Redis 事件 ID 继续，且不重复 Tool 调用。
9. 收到 `harness.loop.completed` 和唯一的 `[DONE]`。
10. 再次刷新。
11. 从 PostgreSQL 按顺序加载且只加载一组 user → assistant(tool_calls) → tool → final assistant Message。

### 17.4 Plan 级验证与回归

P01 必须建立后端统一验证入口，P09 必须在创建前端工程时建立前端统一验证入口。对应入口建立后，后续 Plan 复用以下命令：

```text
uv run --project backend ruff check --config backend/pyproject.toml backend
uv run --project backend mypy --config-file backend/pyproject.toml backend/app
uv run --project backend pytest backend/tests
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```

每个后端 Plan 使用独立 pytest marker（例如 `plan03`）或不与其他 Plan 重叠的测试路径；每个前端 Plan 使用独立测试目录或 Vitest filter/project。每个 subagent 完成自己的 Plan 前必须：

1. 运行本 Plan 的 targeted tests。
2. 运行所有已经存在的相关全量回归。
3. 运行自己修改语言的 lint 和 typecheck。
4. 在交接记录中报告实际命令和结果。

PostgreSQL Enum、JSONB、约束、行锁和并发必须在真实 PostgreSQL 上验证，不能使用 SQLite 替代。Redis Stream ID、阻塞续读、TTL、MAXLEN 和重放必须在真实 Redis 上验证。所有模型测试只能使用 Fake/Scripted `BaseChatModel`，不得访问真实 Provider。异步集成测试使用显式 barrier/event，不以固定时长 `sleep` 证明顺序。

## 18. Phase 1 完成定义

只有同时满足以下条件，Phase 1 才算完成：

- 一条命令可启动 PostgreSQL、Redis、FastAPI 和前端开发环境。
- 数据库迁移和开发用户初始化流程明确。
- 所有 PostgreSQL 模型继承统一审计/软删除 Mixin。
- 左侧对话列表与中间对话流可用。
- 可以创建、切换、改名和软删除对话。
- 可以通过 OpenAI-compatible `BaseChatModelAdapter` 创建 LangChain `BaseChatModel`，并调用配置的 OpenAI、DeepSeek、Qwen 等兼容模型。
- compatibility profile 能隔离 Provider 参数差异，并在服务端保存 Tool Call 所必需但不向前端暴露的 continuation state。
- `langchain.agents.create_agent`、应用 Middleware、通用 Tool Registry、Pydantic 参数校验、顺序 Tool Executor 和 Tool Message 持久化可用；Phase 1 不手写 `StateGraph`。
- 一个 Agent Loop 支持至少两次模型调用和一次 Tool Call。
- Agent 由 FastAPI 进程内后台协程运行，不存在 Worker。
- FastAPI 以单实例、单 Uvicorn worker 运行。
- 不存在独立的执行表、执行 API 或前端执行模型。
- SSE 事件来自 Redis Stream，而不是直接绑在 LLM HTTP 响应上。
- AI Message SSE `data` 使用标准 `chat.completion.chunk`，Tool 和 Agent Loop 生命周期使用 `harness.*` 事件。
- 流式增量不作为 Message 写入 PostgreSQL；每个完整 assistant/tool Message 按 `sequence_no` 持久化。
- 刷新页面后可以从最后事件 ID 继续接收。
- 最终 assistant Message 和 Conversation 的 `agent_status` 原子进入 PostgreSQL；致命失败时保留此前完成的 assistant/tool Message。
- 不同用户的数据访问被隔离。
- 生产镜像包含 SPA，`/` 可直接打开应用。
- 所有 API 位于 `/api/*`。
- Phase 1 依赖中不存在 S3、OpenSandbox、OpenAI Responses、Anthropic、Gemini 或任务队列 SDK。
- `plans/phase1/` 中 P01–P12 均已完成各自验收和交接，P02 冻结契约与实现保持一致。
- 自动化测试覆盖第 17 节的关键场景。

## 19. 实施前与契约冻结检查点

### 19.1 Phase 1 身份默认值

本文档暂按以下默认值编写：

> Phase 1 不制作登录页面，以 `DEV_USER_ID` 驱动的可替换 `CurrentUserProvider` 提供开发身份；正式认证后移。

如果 Phase 1 必须包含真实登录，需要在开始搭建代码前补充认证方案，并调整 API、前端路由、Cookie/Token 和端到端测试范围。

### 19.2 P02 契约 Review Gate

P02 必须通过最小可运行 Spike 和共享 fixtures 明确以下契约，并在 P03–P10 开始前完成 Review：

- Conversation/Message 列表、详情、分页和错误响应的完整 JSON。
- 相同 `client_message_id` 的幂等重放状态码和响应体。
- `harness.message.persisted.data` 的 assistant/tool 判别联合结构。
- `[DONE]` 是否以及如何作为带 Redis Stream ID 的事件保存。
- `harness.stream.reset.reason` 的稳定枚举。
- Completion ID 的生成者及其与 Provider ID、Message ID 的映射。
- Redis `XADD` 失败时 Agent Loop、PostgreSQL 状态和客户端恢复的降级语义。
- 锁定版本下 `create_agent.astream()`、多 stream mode、Middleware 和多个 Tool Call 调度的真实行为。

P02 的结论必须同步回本 SPEC 或受版本控制的公共契约文件。P02 Review 未通过时，不得启动依赖这些契约的后续 Plan。
