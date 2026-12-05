# 麦芽（Mera） Phase 1 工程规范

> 状态：Implemented（维护中；含 `fix-phase1` v1.0 & v2.0 F8 受控修订）  
> 规范版本：0.9（2026-12-05 F8 Turn-First 受控修订）  
> 适用阶段：Phase 1 — 对话脚手架  
> 仓库路线图：`docs/plans/overview.md`

## 1. 文档目的

本文档只定义 麦芽（Mera） Phase 1 的工程边界、技术架构和验收标准。跨阶段路线、阶段状态和新需求工作方式统一由 `docs/plans/overview.md` 管理。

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
8. 一条用户消息当前触发一次 Agent Loop；`Turn` 表预留 `attempt_no`、`parent_turn_id` 与 `is_active` 以兼容未来重生成，但 Phase 1 仍不暴露用户级重新生成或编辑回滚交互。一个 Agent Loop（即一个 `Turn`）内可以包含多次模型调用、多个 assistant Message 和多个 Tool Message。
9. 浏览器断开不会终止 Agent Loop；Agent 产生的事件先写入临时事件缓冲，再由 SSE 接口读取。
10. SSE 需要覆盖浏览器刷新、EventSource 断线重连和短暂网络故障，不保证在后端进程重启后继续原 Agent Loop。
11. Phase 1 实现通用 Tool Registry、参数校验、执行器和 Tool Message 持久化，但不接入 OpenSandbox、待办工具、产物工具和 S3；测试使用无业务副作用的 Fake LangChain Tool。
12. Phase 1 以 OpenAI-compatible Chat Completions API 作为 Provider 接入基线，以覆盖 OpenAI、DeepSeek、Qwen 等兼容服务；Provider Adapter 必须向 LangChain Agent 提供标准 `BaseChatModel`，Provider 原始响应不得直接透传到业务层或浏览器。
13. （2026-12-05 受控修订，见 `docs/specs/fix-phase1/SPEC.md` v1.0 & v2.0 F8）在领域层、PostgreSQL、HTTP API 与前端中正式采用 **Turn-First** 模型：`POST /api/v1/conversations`（`202`）统一承担新建会话+首轮与已有会话续轮（取消空会话与 `POST /conversations/{id}/messages`）；`GET /api/v1/conversations/{id}/turns` 按 `turn_no` 倒序分页（默认 20、上限 50，内嵌 `user_message` 与 `final_message`，无会话级 `total_usage`）；`GET /api/v1/conversations/{id}/messages?turn_id=...` 按必填 `turn_id` 列表（1..50）批量查询步骤消息；`GET /api/v1/conversations/{id}/turns/{turn_id}` 提供单轮查询；SSE 路由固定按 `turn_id` 寻址（`GET /api/v1/conversations/{id}/turns/{turn_id}/events`），终态事件携带完整计数与时间戳供前端原地收敛（零全量重载）；`Conversation` 保留 `agent_status`、`last_error_*` 表字段并在 `ConversationResponse` 新增 `active_turn_id`、移除 `events_url`。
14. 浏览器收到的 AI Message 增量采用 OpenAI Chat Completions `chat.completion.chunk` 数据结构；Tool 和 Agent Loop 生命周期使用 `agent.*` 应用事件。
15. SSE delta 只进入 Redis，不写入 PostgreSQL；每次模型调用形成的完整 assistant Message 和每个 Tool Message 都必须按顺序持久化。
16. Phase 1 按 `docs/plans/phase1/00-overview.md` 定义的独立 Plan 实施；公共契约和 Fake/Fixture 必须先冻结，后续 Plan 不得在自己的范围内静默修改共享协议。

## 3. Phase 1 范围

### 3.1 目标和边界

目标是跑通下面的最小闭环：

```text
进入应用
  → 查看或创建对话
  → 发送用户消息
  → 后端后台协程运行 Agent Loop
  → 模型可能产生 Tool Call
  → 后端执行 Tool 并把 Tool Result 交回模型
  → 重复模型调用和 Tool 执行，直到产生最终回复
  → 浏览器通过 SSE 接收标准 Chat Completion 消息增量和 agent 生命周期事件
  → 刷新页面
  → 从最后已消费事件继续接收
  → 完整 assistant/Tool Message 按生成顺序持久化
```

Phase 1 包含：

- 左侧对话列表。
- 中间消息列表和消息输入框。
- 对话及完整 Message 历史的 PostgreSQL 持久化。
- 基于 `langchain.agents.create_agent`、由 LangGraph runtime 执行并支持多轮 Tool Call 的标准 Agent Loop。
- 通用 Tool Registry、Pydantic 参数校验、并行执行协调器和测试用 Fake Tool。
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

### 3.2 实施资料

- 契约与 golden fixtures：`docs/contracts/phase1/`。
- 计划总览、依赖关系和执行波次：`docs/plans/phase1/00-overview.md`。
- 可执行 Plan：`docs/plans/phase1/01-foundation.md` 至 `docs/plans/phase1/12-packaging-e2e.md`。

Phase 1 的 Plan 必须以本 SPEC 和已冻结契约为输入。Plan 如果发现两者冲突或契约无法实现，必须停止并进行受控修订，不能在实现中产生第二套协议。

## 4. Phase 1 总体架构

Phase 1 的领域关系（经 2026-12-05 受控修订）固定为：

```text
Conversation 1 ── N Turn
Conversation 1 ── 0..1 running Turn（PostgreSQL 部分唯一索引强约束）
User Message 1 ── 1..N Turn（当前阶段保持 1:1，预留 attempt_no / is_active 支持未来重生成）
Turn 1 ── 0..N 本轮生成的 assistant / tool Message
Assistant Message 1 ── 0..N Function Tool Call
Function Tool Call 1 ── 1 Tool Message
```

`Turn` 是单次 Agent Loop 执行的权威事实记录与数据分析主表，承载本轮状态机、起止与首字时间、Provider/Model 快照、调用统计、累计 Token 用量（`usage`）与错误归因；历史 `Turn` 永不被后续轮次覆盖。`Conversation` 的 `agent_status`、`last_error_*`、`agent_started_at` 和 `agent_finished_at` 保留为最新状态摘要，并在同一事务中与 `Turn` 同步更新。LangChain Agent、LangGraph runtime 或 Provider 内部技术执行 ID 不得演变为对外协议。

Tool Call 在 Agent Loop 运行期间可以暂时没有 Tool Message；Agent Loop 进入 `completed` / `failed` 等终态前，每个已持久化 Tool Call 都必须恰好有一个对应 Tool Message。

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
- 所有未捕获异常必须转换为 `agent.loop.failed` 事件，并将 Conversation 的 `agent_status` 更新为 `failed`。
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
- `agent.message.persisted` 到达后，将对应的临时 assistant/tool 展示替换或合并为后端正式 Message。
- `agent.loop.completed` 和随后唯一的 `data: [DONE]` 表示整个 Agent Loop 成功结束；此时同步 Message 列表并清理本轮临时状态。
- reducer 必须按 SSE 事件 ID 去重。
- 每消费一个事件，把 `request_message_id`、最后事件 ID、已聚合的 `streamingMessages` 和 Tool 展示状态一起写入 `sessionStorage`，Key 至少包含当前 `user_id` 和 `conversation_id`。
- 页面刷新后先恢复临时消息和 Tool 状态，再从保存的事件 ID 之后续接；如果本地快照不存在或不属于当前 user Message，则从 `0-0` 回放当前 Redis Stream。
- 用户发送新消息前清理该 Conversation 的旧快照；Agent Loop 结束并完成消息同步后，也清理对应快照。

前端消息流的展示单元按 Agent Loop 组织：

- user Message 仍作为独立的用户气泡。
- 同一 `request_message_id` 下的全部 assistant Message、Tool Call 和 Tool Message 必须收敛到同一个 麦芽（Mera） 回复组，组内保持 `sequence_no`、Completion 和 Tool Call 的原有顺序。
- 当前运行中 Loop 的临时 assistant 和 Tool 状态使用 Stream State 中的 `requestMessageId` 加入同一回复组；不为展示新增 Run/Execution 业务实体。
- 同一回复组内连续的 Tool Call 以可折叠步骤组展示，每个 Tool 仍保留 pending/started/completed/failed 状态和参数、结果详情。
- 实时 assistant 正文使用 Element-Plus-X v2 推荐的 `MarkdownRenderer` `enable-animate` 增量动画；已持久化的历史消息不重放打字效果。
- Element-Plus-X v2 的打字渲染适配局限在 `App*` 组件层，Store 与 SSE 协议不得依赖组件库渲染 API。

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
      models.py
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
    common/
      config.py
      errors.py
      logging.py
      provider.py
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
docs/
  contracts/
    phase1/
  plans/
    overview.md
    phase1/
  specs/
    phase1/
      SPEC.md
compose.yaml
Dockerfile
pyproject.toml
uv.lock
```

Repository 负责数据库访问；Service 负责编排业务；API 层只处理协议、依赖注入和错误映射。Agent 层不得直接依赖 FastAPI Request 或 Response。

目录职责：

- `agent/factory.py`：使用 Provider Adapter、Tool Registry、System Prompt 和 Middleware 构建 `create_agent` 实例，不包含 HTTP 逻辑。
- `agent/context.py`：把 PostgreSQL Message 和服务端私有 `provider_state` 转换为 LangChain Message，并负责上下文边界。
- `agent/contracts.py` 和 `agent/models.py`：保存 P02 冻结的内部 Base 接口与 Pydantic 数据模型；公共类型由 `agent/__init__.py` 统一导出，后续 Plan 只能消费，不能各自复制一套。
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
- `AgentEventEnvelope`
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

所有时间使用 UTC `timestamptz`。实体主键统一使用 PostgreSQL `BIGINT GENERATED ALWAYS AS IDENTITY`，逻辑关联列统一使用 `BIGINT`，所有表由 Alembic 管理。**（2026-12-05 受控修订）全库所有表严禁建立物理外键（`FOREIGN KEY` / `ForeignKeyConstraint`）**；表间引用完整性与并发一致性由事务行锁、部分唯一索引及应用 Service / Repository 层保障，存量 4 个物理外键（`fk_conversations_user_id_users`、`fk_messages_user_id_users`、`fk_messages_conversation_id_conversations`、`fk_messages_request_message_id_messages`）由维护迁移统一拆除。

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
| `user_id` | BIGINT | 资源所有者（逻辑关联 `users.id`，无物理外键） |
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
| `user_id` | BIGINT | 冗余保存所有者，用于明确隔离（逻辑关联 `users.id`，无物理外键） |
| `conversation_id` | BIGINT | 所属对话（逻辑关联 `conversations.id`，无物理外键） |
| `sequence_no` | BIGINT | Conversation 内严格递增的消息顺序 |
| `role` | enum | `user` / `assistant` / `tool` |
| `content` | jsonb nullable | OpenAI Chat Message 兼容内容；Phase 1 使用 JSON string，后续可扩展 content parts |
| `tool_calls` | jsonb nullable | assistant Message 产生的完整 Function Tool Call 数组 |
| `tool_call_id` | varchar nullable | tool Message 所响应的 Tool Call ID |
| `request_message_id` | BIGINT nullable | 本 Message 所属 Agent Loop 的触发 user Message（逻辑关联 `messages.id`，无物理外键） |
| `turn_id` | BIGINT nullable | 本 Message 所属执行轮次（逻辑关联 `turns.id`，无物理外键） |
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

- user Message 的 `request_message_id` 和 `turn_id` 均为 `NULL`（由 `turns.request_message_id` 逻辑关联该 user Message）；本轮生成的所有 assistant/tool Message 都必须设置 `request_message_id` 与 `turn_id`。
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
- `messages(user_id, conversation_id, turn_id, sequence_no)`。
- `messages(user_id, conversation_id, client_message_id)` 在 `client_message_id` 非空时唯一。
- （2026-12-05 受控修订）`uq_messages_turn_tool_call`：role 为 `tool` 且 `tool_call_id` 非空时，`messages(turn_id, tool_call_id)` 唯一，替代原 `uq_messages_conversation_tool_call`，确保同一轮内每个 Tool Call 只持久化一个 Tool Message 且不阻碍未来失效 Turn 历史保留。
- user Message 必须有非空 `content` 和 `client_message_id`，且不得设置 `tool_calls`、`tool_call_id`、`request_message_id`、`turn_id` 或 `provider_state`。
- assistant Message 必须设置 `request_message_id` 与 `turn_id`，不得设置 `client_message_id` 或 `tool_call_id`，并且 `content`、`tool_calls` 至少一个非空；只有 assistant Message 可以设置 `provider_state`。
- tool Message 必须设置 `request_message_id`、`turn_id`、`tool_call_id` 和 `content`，不得设置 `client_message_id`、`tool_calls` 或 `provider_state`。
- `request_message_id` 必须指向同一 Conversation 内 role 为 `user` 的 Message；`turn_id` 必须指向同一 Conversation 内所属 `Turn`；跨行约束由 Service 在事务中校验。
- 创建消息时使用 `SELECT ... FOR UPDATE` 锁定 Conversation；只有 `agent_status != running` 才能开始新的 Agent Loop。
- `sequence_no` 在持有 Conversation 行锁时分配，任何读取上下文和消息列表都按 `sequence_no` 排序，不依赖时间戳决定先后。
- API 不提供重新生成接口；相同 `client_message_id` 的重复请求不得再次执行 Agent Loop。

### 8.5 turns（2026-12-05 受控修订新增）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT Identity PK | 全局唯一 `turn_id` |
| `user_id` | BIGINT | 资源所有者（逻辑关联 `users.id`，无物理外键） |
| `conversation_id` | BIGINT | 所属对话（逻辑关联 `conversations.id`，无物理外键） |
| `turn_no` | BIGINT | 会话内单调递增轮次序号（`> 0`） |
| `parent_turn_id` | BIGINT nullable | 逻辑关联前一个生效 `Turn`（首轮为 `NULL`） |
| `request_message_id` | BIGINT | 触发本轮的 `user` Message（逻辑关联 `messages.id`，无物理外键） |
| `attempt_no` | INTEGER | 同一 `request_message_id` 下的尝试序号（默认 `1`，`> 0`） |
| `is_active` | BOOLEAN | 是否处于当前生效主线（默认 `TRUE`） |
| `final_message_id` | BIGINT nullable | 成功结束时的最终 `assistant` Message（逻辑关联 `messages.id`，无物理外键） |
| `turn_status` | turn_status enum | `running` / `completed` / `failed` |
| `provider` | varchar(100) | 本轮实际使用的 Provider 标识 |
| `model` | varchar(200) | 本轮实际使用的模型名 |
| `started_at` | timestamptz | 本轮开始时间 |
| `first_token_at` | timestamptz nullable | 首次收到模型增量内容的时间（TTFT） |
| `finished_at` | timestamptz nullable | 本轮进入终态时间 |
| `model_calls` | INTEGER | 本轮实际模型调用次数（默认 `0`） |
| `tool_calls` | INTEGER | 本轮实际 Tool 调用次数（默认 `0`） |
| `input_tokens` | BIGINT nullable | 本轮累计输入 Token（Provider 返回 usage 时累加） |
| `output_tokens` | BIGINT nullable | 本轮累计输出 Token（Provider 返回 usage 时累加） |
| `total_tokens` | BIGINT nullable | 本轮累计总 Token（Provider 返回 usage 时累加） |
| `error_code` | varchar(100) nullable | 失败时的稳定脱敏错误码 |
| `error_message` | text nullable | 失败时的脱敏错误文案 |
| `status` | record_status enum | `normal` / `deleted` |
| `created_at` | timestamptz | 创建时间 |
| `updated_at` | timestamptz | 更新时间 |

约束和索引：`uq_turns_conversation_turn_no`、`uq_turns_conversation_request_attempt`、部分唯一索引 `uq_turns_active_request_message`（`WHERE status = 'normal' AND is_active = TRUE`）与 `uq_turns_conversation_running`（`WHERE status = 'normal' AND turn_status = 'running'`）、`ck_turns_terminal_shape`，以及 `ix_turns_user_conversation_status_turn_no_desc`、`ix_turns_user_conversation_active_parent`、`ix_turns_analytics_created_status_model`。软删除对话时，在同一事务中同步将所属 `turns` 与 `messages` 更新为 `status = 'deleted'`。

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

Agent 上下文 `load_context(context)` 从 PostgreSQL 中按 `sequence_no <= request_message.sequence_no` 过滤，且 `assistant` / `tool` 消息仅加载所属 `Turn` 为 `status = 'normal' AND is_active = TRUE` 的生效主线记录，按 `sequence_no` 严格排序并从末尾有界窗口回溯至完整 tool-call 分组边界，不能截断拆散 `assistant.tool_calls` 与对应 `tool` Message。服务端通过 `create_agent` 的 `system_prompt` 注入应用 System Prompt，不把它作为用户可见 Message 持久化。

Phase 1 至少包含以下内部 Middleware 职责（注意 `create_agent` 对 `aafter_model` 逆序执行，因此 `LimitMiddleware` 须在 `MessagePersistenceMiddleware.aafter_model` 之前完成校验）：

- **Message Persistence Middleware**：在一次模型调用形成完整 `AIMessage` 后、执行 Tool 或进入下一次模型调用前，持久化完整 assistant Message（含合法 `id` + `name` 的可自愈 `invalid_tool_calls`，缺失 `id` 或 `name` 时抛出 `agent_invalid_tool_call`）；最终 assistant Message 先落库但不提前把 PG 状态切换为 `idle`。
- **Tool Execution Middleware**：在 Tool 真正执行前后发布生命周期事件，对可归并的 `invalid_tool_calls` 直接产出 `tool_invalid_arguments` `ToolMessage` 持久化并发射 `agent.tool.failed`，并确保所有 Tool Result 在返回 Agent State 前已作为 tool Message 持久化。
- **Limit Middleware**：限制一次 Agent Loop 的模型调用次数和 Tool Call 总数，并把达到限制映射为应用稳定错误码。可以复用 LangChain 内置 Middleware，但应用错误码和错误响应不得依赖 LangChain 的异常文本。

Middleware 的执行顺序属于应用契约，必须由集成测试固定。Agent Runner 负责整个 Agent Loop 的开始、成功完成、致命失败和终态修复，不把这些职责交给 Provider SDK。

Middleware 不得绕过 Runner 独立调用 `BaseAgentEventSink` 或 Redis。Middleware 通过 LangChain Runtime Stream Writer 产生应用内部类型化事件；Runner 按 `astream(version="v2")` 的到达顺序，把 `messages`、`custom` 和终态事件统一转换并调用 `BaseAgentEventSink`，Redis Adapter 再写入同一个 Redis Stream，从而保证 token delta、`agent.message.persisted`、Tool 生命周期和 `[DONE]` 的顺序。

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
- 一个 assistant Message 产生多个 Tool Call 时，Tool Execution Middleware 必须先从完整 `tool_calls[]` 冻结调用 ID、参数、index 和共享 Execution Context，然后允许各 Tool Handler 并行执行。不得依赖 Provider 的 `parallel_tool_calls` 参数解释应用侧并发语义。
- 并行只覆盖 Tool Handler 执行阶段；Tool Result 必须按 `tool_calls[]` index 进入有序提交阶段，依次完成 tool Message 持久化、`message.persisted` 和 `tool.completed` / `tool.failed` 终态事件，再返回 Agent State。这保证 PostgreSQL Message 和终态事件仍按原 Tool Call 数组顺序稳定。
- `tool.started` 表示实际 Handler 已进入执行；多个 started 事件可在任一结果提交前出现。并行 Tool 之间不建立副作用先后关系，依赖顺序副作用的任务必须由模型拆成多轮 Tool Call。
- Tool 开始前发送 `agent.tool.started`；成功或可恢复失败后持久化一条 tool Message，再发送 `agent.tool.completed` 或 `agent.tool.failed`。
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
- Middleware 和 Tool 使用 Runtime Stream Writer 向 `custom` 模式发送应用内部类型化事件；只有 Runner 可以把它们转换为本规范定义的 `agent.*` 事件并写入 Redis。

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
`api_key`、`request_timeout_seconds`、`max_retries` 和可选 `stream_usage: bool | None = None`（`None` 时跟随 Profile 默认 `supports_stream_usage`：`openai`、`deepseek`、`qwen` 为 `True`，`custom` 为 `False`；显式布尔值覆写 Profile 默认值）。

后续原生 OpenAI Responses、Anthropic Messages 和 Gemini `generateContent` 通过新增 `BaseChatModelAdapter` 实现，不改变 LangChain Agent Factory、PostgreSQL Message 结构和浏览器 SSE 协议。

### 9.4 Agent Loop 执行顺序

1. API 校验当前用户对 Conversation 的所有权，并使用 `SELECT ... FOR UPDATE` 锁定该 Conversation。
2. 根据 `client_message_id` 检查幂等性；相同请求直接返回原 Conversation、Message 和对应 `Turn`，不再次启动 Agent Loop。
3. 如果这不是重复请求且 `agent_status=running`，返回 `409`，不创建新消息。
4. 在数据库事务中分配下一个 `sequence_no` 并创建 user Message，同时创建 `Turn(turn_status=running, parent_turn_id=上一条生效 Turn id, attempt_no=1, is_active=TRUE)`。
5. 把 Conversation 更新为 `agent_status=running`，清空上一次错误，然后提交事务。
6. 不清理历史 Redis Stream；调用 `TaskRegistry.start(conversation_id, turn_id, request_message_id)`，使事件按 `conversation:{conversation_id}:turn:{turn_id}:events` 隔离。
7. API 返回 `202 Accepted`，响应包含 Conversation、刚创建的 `user_message`（`turn_id=null`）以及 `turn`。
8. Agent 协程写入 `agent.loop.started`，从 PostgreSQL 按 `load_context` 加载生效主线上下文，通过 Provider Adapter 创建 `BaseChatModel`，并从当前 Registry 构造 LangChain Tools。
9. Agent Factory 使用模型、Tools、System Prompt 和应用 Middleware 调用 `create_agent`；Runner 通过 `agent.astream(..., stream_mode=["messages", "updates", "custom"], version="v2")` 运行本轮 Agent。
10. Runner 把 `messages` 流中的 `AIMessageChunk` 转换为标准 `chat.completion.chunk` 并先调用 `BaseAgentEventSink`；Redis Adapter 将其 `XADD` 到 Redis，同时 Runner 在内存中按 Completion ID 聚合当前 assistant Message（仅含 `usage` 的流尾 chunk 安全忽略不报错）。Provider 私有字段不得进入浏览器事件。
11. 当前模型调用结束后，`LimitMiddleware` 先于 `MessagePersistenceMiddleware` 执行 `aafter_model` 校验；随后 `MessagePersistenceMiddleware` 校验完整 `AIMessage`（含 F3 方案 A 对 `invalid_tool_calls` 的分流）、累加本步 `usage_metadata`、提取 `provider_state` 并持久化 assistant Message：
    - 如果包含合法或可归并 `tool_calls`，在事务中分配 `sequence_no`、持久化 assistant Message，提交后通过 Runtime Stream Writer 发出内部 `message.persisted` 事件，然后才允许 Tool 执行；Runner 将该事件转换为 `agent.message.persisted` 并交给 `BaseAgentEventSink`。
    - 如果不包含任何 Tool Call，持久化最终 assistant Message（此时暂不提前将 PG 切换为 `idle`，留待终态顺序收口）。
12. Tool Execution Middleware 对 assistant Message 中的 Tool Call 执行“并行 Handler、有序提交”：
    - 从完整 `tool_calls[]` 注册隔离的并行批次，校验连续 index、唯一 `tool_call_id` 和共享 Execution Context；对缺失可解析参数的 `invalid_tool_calls` 条目直接产出 `tool_invalid_arguments` 的错误 Tool Result。
    - 每个调用在实际进入 Tool Executor 前写入 `agent.tool.started`，随后各 Tool Executor 调用可并行运行。
    - 执行完成后按 `tool_calls[]` index 等待提交令牌；无论成功还是可恢复失败，都在事务中持久化一条匹配 `tool_call_id` 的 tool Message。
    - 提交后通过 Runtime Stream Writer 依次发出内部 `message.persisted` 和 `tool.completed` 或 `tool.failed` 事件，Runner 将其转换为对应 `agent.*` 事件并交给 `BaseAgentEventSink`；释放下一 index 后把对应 LangChain `ToolMessage` 返回 Agent State。
13. 所有 Tool Message 持久化并进入 Agent State 后，LangChain Agent 自动再次调用模型，重复步骤 10–12，直到产生无 Tool Call 的最终 assistant Message 或达到循环限制。
14. （2026-12-05 受控修订 F2 终态收口顺序）graph 正常退出后，Runner 先向 Redis 写入 `agent.loop.completed`（附带 `final_message_id` 与累计 `usage`）和唯一的 `data: [DONE]`，随后释放 `TaskRegistry` 的活跃 `conversation_id` 槽位（同时在 draining 集合保持强引用直到协程退出），再在同一事务中提交 `complete_turn`（将 `Turn` 置为 `completed` 并同步将 `Conversation` 置为 `idle`）。
15. Agent Loop 遇到致命错误（含缺失 `id` 或 `name` 的 `agent_invalid_tool_call`）时，Runner 保留此前已经完成的 assistant/tool Message，不持久化当前尚未完成的 assistant delta；对任何已持久化但尚无结果的 Tool Call 补写 `tool_not_executed` 或 `tool_result_unknown` 等脱敏终止 Tool Message，在同一事务中将 `Turn` 与 `Conversation` 更新为 `failed`，并写入 `agent.loop.failed`（附带截至此刻已消耗的 `usage`）。

`failed` 只表示该 Conversation 最近一次 Agent Loop 失败，不表示 Conversation 永久不可用。下一条合法用户消息可以把它重新置为 `running`。

### 9.5 Phase 1 扩展兼容边界

本节只约束 Phase 1 不得关闭的扩展边界，不直接充当后续 Phase 的实施方案。后续需求仍必须先在 `docs/plans/overview.md` 定位 Phase，再由对应 Phase SPEC 重新确认设计。

Permission Mode、Hook、Memory 和上下文压缩原则上优先扩展 `create_agent` 的 Middleware、Runtime Context、Checkpointer 和 Store，不因为这些横切能力重写标准 Agent Loop：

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

（2026-12-05 受控修订）每个 `Turn` 使用按 `turn_id` 隔离的临时 Key，依赖 TTL 自然过期，**不再执行跨轮 `clear()`**：

```text
conversation:{conversation_id}:turn:{turn_id}:events
```

要求：

- Redis Stream ID 直接作为 SSE `id`。
- Redis 每条记录至少保存事件种类和待发送的 `data`；重放时必须生成与首次发送语义相同的 SSE。
- 每次 `XADD` 后刷新 Key TTL。
- 默认事件 TTL 为 24 小时，可通过配置调整。
- 使用近似 `MAXLEN` 控制单个 `Turn` 的最大事件数。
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
data: {"id":"chatcmpl_agent_01","object":"chat.completion.chunk","created":1784971200,"model":"deepseek-v4-pro","choices":[{"index":0,"delta":{"role":"assistant","content":"你好"},"finish_reason":null}]}

```

Tool Call 参数增量同样使用标准 `delta.tool_calls[]`：

```text
id: 1721908800010-0
data: {"id":"chatcmpl_agent_01","object":"chat.completion.chunk","created":1784971200,"model":"deepseek-v4-pro","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_abc","type":"function","function":{"name":"get_weather","arguments":"{\"city\":\"杭"}}]},"finish_reason":null}]}

```

Provider Adapter 必须为一次模型调用生成稳定的 Completion ID。上游 Provider 如果提供可用 ID，可将其保存在 Message `metadata` 中；浏览器协议不得依赖 Provider ID 的具体格式。

### 10.4 Agent 应用事件

Tool 执行和整个 Agent Loop 生命周期不属于 OpenAI 单次 Chat Completion 协议，使用带命名空间的 SSE `event`：

| 事件 | data | 说明 |
| --- | --- | --- |
| `agent.loop.started` | provider、model | Conversation 的 Agent Loop（所属 `turn_id`）开始 |
| `agent.message.persisted` | message_kind、completion_id/tool_call_id、message、usage（assistant 可选，tool 为 `null`） | 一条完整 assistant/tool Message 已持久化 |
| `agent.tool.started` | tool_call_id、name | Tool 开始执行 |
| `agent.tool.completed` | tool_call_id、message_id | Tool 成功且 Tool Message 已持久化 |
| `agent.tool.failed` | tool_call_id、message_id、code、message | Tool 可恢复失败；错误 Tool Message 已持久化，Agent Loop 可以继续 |
| `agent.loop.completed` | final_message_id、usage（可选） | 最终 assistant Message 已持久化，准备进入 `completed`/`idle` 终态 |
| `agent.loop.failed` | code、message、usage（可选） | Agent Loop 致命失败，Turn 与 Conversation 进入 `failed` |
| `agent.stream.reset` | reason | 游标或临时流已不可用，要求客户端通过 HTTP 重新同步 |

Agent 事件统一使用以下 JSON 信封（含顶层 `turn_id`）：

```json
{
  "schema_version": 1,
  "conversation_id": "123",
  "request_message_id": "456",
  "turn_id": "789",
  "type": "agent.tool.started",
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
event: agent.tool.started
data: {"schema_version":1,"conversation_id":"123","request_message_id":"456","turn_id":"789","type":"agent.tool.started","created_at":"2026-07-25T12:00:00Z","data":{"tool_call_id":"call_abc","name":"get_weather"}}

```

普通 OpenAI chunk 不设置自定义 `event` 名称，使用 EventSource 默认的 `message` 事件；Agent 事件必须显式设置 `event: agent.*`。标准 OpenAI 消费者可以只处理默认 message 事件，应用前端同时监听所需的 Agent 事件。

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
- 如果收到 `agent.stream.reset` 或发生 `corrupt_event`，关闭当前 EventSource，通过普通 HTTP 同步刷新 Conversation 详情（`agent_status`）、Message 列表及 Turn 用量，避免输入框被永久锁死。
- 如果收到 `data: [DONE]`，确认已处理 `agent.loop.completed`，同步持久化 Message 与 Turn 状态后正常关闭本轮连接。

服务端行为：

- 先校验 Conversation 的 `user_id`，再根据当前最新正常 `Turn`（`state.turn_id`）定位 Stream Key `conversation:{conversation_id}:turn:{turn_id}:events` 读取 Redis。
- 使用阻塞 `XREAD`，但阻塞时间小于心跳周期。
- 空闲时输出 SSE comment heartbeat，例如 `: ping`。
- （2026-12-05 受控修订）当 `agent_status=running`、游标为 `0-0` 且该 `turn_id` Stream 尚无任何事件时，进入冷启动 `XREAD BLOCK` 循环等待首条事件（在心跳轮询中复核 PostgreSQL `Turn` 状态，仅在已入终态且流缺失或超过冷启动阈值时发出 `agent.stream.reset`）。
- Conversation 的 `agent_status` 已不是 `running`，且当前连接已消费完全部事件后，正常关闭连接。
- 非 `0-0` 游标早于 Redis 中最早可用事件，或 Redis Stream 在本轮运行期间异常丢失时，发送一次 `agent.stream.reset` 后关闭连接。
- Conversation 的 `agent_status` 已不是 `running`，但 Redis Stream 已不存在时，发送一次 `agent.stream.reset` 后关闭连接。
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
| GET | `/api/v1/conversations/{id}/turns` | （2026-12-05 受控修订新增）只读获取当前对话各生效 `Turn` 元数据及累计 `total_usage` |
| GET | `/api/v1/conversations/{id}/events` | 当前 Agent Loop（按最新 `turn_id`）的 SSE，支持 `after` |

### 11.3 Messages

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/conversations/{id}/messages` | 创建 user Message 与 running `Turn` 并启动 Agent Loop；运行期间可以依次产生多个 assistant/tool Message |

删除 Conversation 时：

- 如果 `agent_status=running`，返回 `409`。
- 在同一个数据库事务中，将 Conversation、其 `Turn` 及其 Message 的 `status` 更新为 `deleted`。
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
    "turn_id": null,
    "status": "normal"
  },
  "turn": {
    "id": "789",
    "conversation_id": "123",
    "turn_no": "1",
    "parent_turn_id": null,
    "request_message_id": "456",
    "attempt_no": 1,
    "is_active": true,
    "turn_status": "running",
    "final_message_id": null,
    "provider": "openai_chat_completions",
    "model": "scripted-test-model",
    "model_calls": 0,
    "tool_calls": 0,
    "usage": null,
    "error": null,
    "started_at": "2026-07-25T12:00:00Z",
    "first_token_at": null,
    "finished_at": null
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
`application`、`database`、`redis`、`auth`、`logging`、`llm`、`agent`、`events` 八个领域分组；
字段采用 snake_case。`application.web` 保存 SPA 装配配置，`agent` 下按 `loop`、`messages`、`tools`
聚合 Agent Runtime 配置，`events` 下按 `sse` 与 `redis_stream` 区分传输和留存配置。默认从仓库工作
目录读取 `backend/config.yaml`，可通过 `MERA_CONFIG_FILE` 指定其他文件。

部署环境可以使用 `MERA_<分组>__<子分组>__<字段>` 覆盖单个 YAML 值，例如
`MERA_LLM__CONNECTION__API_KEY`，环境变量优先级高于 YAML。

要求：

- 提供不含真实密钥的 `backend/config.example.yaml`，本地 `backend/config.yaml` 不提交。
- Secret 不得出现在日志、API 响应或 SSE data。
- 启动时校验必填配置。
- Phase 1 的 `LLM_PROVIDER` 固定为 `openai_chat_completions`；`LLM_COMPATIBILITY_PROFILE` 至少支持 `openai`、`deepseek`、`qwen` 和保守的 `custom`，不得仅凭 `base_url` 猜测 Provider 行为。
- compatibility profile 决定可发送的可选参数、Tool Call/reasoning 字段映射、`supports_stream_usage` 默认值（`openai`/`deepseek`/`qwen` 为 `True`，`custom` 为 `False`）和 `provider_state` 处理；`custom` 默认只使用 Chat Completions 的公共子集。`llm.stream_usage: bool | None = None` 可显式覆写 Profile 默认值。
- `logging` 配置日志级别、格式、日期格式、按级别的控制台颜色，以及 `console` / `file`
  输出目标；文件输出必须支持大小轮转，且不得在 Agent/HTTP 协程中直接执行文件 I/O。
- 配置类按 Application、Database、Redis、Auth、Logging、LLM、Agent、Events 分组；具体 Tool
  配置必须位于 `agent.tools`，不得继续增加平铺的根级 Tool 配置。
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
- Tool 参数校验或执行失败时，优先形成脱敏的错误 Tool Message，并通过 `agent.tool.failed` 通知；该事件不等于整个 Agent Loop 失败。
- Agent 启动后的致命错误通过 `agent.loop.failed` SSE 事件表达，并更新 Conversation；此前完整的 assistant/tool Message 保留，当前未完成的临时 assistant delta 不创建 Message。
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
- 同一 assistant Message 的多个 Tool Handler 并行执行；Tool Message 持久化和终态事件按 `tool_calls[]` index 有序提交。
- 任一并行调用发生致命异常或取消时，批次进入 aborted 并唤醒等待提交的调用；已进入 Handler 的外部副作用无法由协调器回滚，有副作用 Tool 必须以 `tool_call_id` 实现幂等。
- 每个 Tool 有执行超时和最大输出大小；超过限制按 Tool 或 Agent Loop 错误处理。
- 每个 Turn 的临时 Redis Stream 设 TTL 和 MAXLEN。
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
- 删除 Conversation 会在同一事务中软删除其 Turn 和 Message，并刷新 `updated_at`。
- 其他用户访问资源返回 `404`。
- `client_message_id` 幂等。
- Conversation 行锁与 `agent_status` 对并发 Agent Loop 的约束。
- 一条 user Message 最多触发一次 Agent Loop，但该 Agent Loop 可以产生多个 assistant/tool Message。
- Message `sequence_no` 在 Conversation 内唯一且严格递增，消息读取不依赖时间戳排序。
- assistant Message 的分片 Tool Call arguments 能按 `index` 正确聚合并持久化为完整 `tool_calls`。
- Provider 私有 reasoning delta 不污染标准 OpenAI chunk；Tool Call 所必需的 continuation state 能写入并从服务端私有 `provider_state` 恢复。
- Message API、SSE、日志和前端 Store 均不暴露 `provider_state`。
- `openai`、`deepseek`、`qwen` 和 `custom` compatibility profile 只发送各自允许的参数，不能仅凭 Base URL 猜测。
- 一个 assistant Message 中的多个 Tool Handler 能在 barrier 证明下重叠执行，并各自产生唯一的 tool Message。
- 即使后一个 Tool 先执行完成，tool Message、`message.persisted` 和 terminal Tool 事件仍按 `tool_calls[]` index 提交。
- Message Persistence Middleware 总是在 Tool 执行或下一次模型调用前提交完整 assistant Message。
- Tool Execution Middleware 总是在把 `ToolMessage` 返回 Agent State 前提交对应数据库 tool Message。
- Middleware 顺序变化会导致集成测试失败，LangChain/LangGraph 升级不得静默改变落库和事件时序。
- Middleware、Tool 和 Provider Adapter 不直接调用 Redis 或 `BaseAgentEventSink`；同一 Agent Loop 的全部 SSE 事件只由 Runner 单点有序提交给 `BaseAgentEventSink`，Redis Adapter 是唯一执行实际 `XADD` 的实现。
- `request_message_id` 能把同一 Agent Loop 产生的全部 assistant/tool Message 关联到触发 user Message。
- Tool 参数经过 Pydantic 校验；未知 Tool、非法参数、超时和超大输出产生稳定且脱敏的错误。
- 可恢复 Tool 失败产生 `agent.tool.failed` 和错误 Tool Message 后，模型仍可继续调用。
- 达到模型调用次数或 Tool Call 总数限制时，Agent Loop 进入 `failed`。
- Agent Loop 运行期间 PostgreSQL 中不存在流式占位 assistant Message。
- Agent Task 不随发送消息请求结束而取消。
- 默认 message SSE 的 `data` 满足 OpenAI `chat.completion.chunk` Schema，且不包含应用自定义顶层字段。
- `delta.tool_calls[]`、`finish_reason=tool_calls`、最终 finish reason 和唯一 `[DONE]` 的顺序正确。
- Agent SSE 事件包含合法 `id`、`event: agent.*` 和 JSON `data`。
- SSE Redis 游标 ID 与 JSON Completion ID 被独立处理。
- 断开 SSE 后 Agent 继续写 Redis。
- 使用 `after` 重连只获取后续事件。
- 重复事件不会造成 assistant/tool Message 或 Tool 展示状态重复。
- 每个完整的中间 assistant/tool Message 都在下一次模型调用前可从 PostgreSQL 读取。
- Agent 成功后先持久化最终 assistant Message 并发布 `agent.loop.completed` 与 `[DONE]`，随后由 `complete_turn` 原子持久化 Turn `completed` 状态和 Conversation `idle` 状态。
- Agent 致命异常后的 `agent.loop.failed` 和 Conversation `failed` 状态；此前完整 Message 保留，当前未完成 assistant delta 不持久化。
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
- `agent.message.persisted` 会把临时 assistant/tool 展示替换为正式 Message。
- Tool 卡片正确显示 started、completed 和 failed。
- 按事件 ID 去重。
- 页面刷新后使用保存的游标恢复。
- Agent Loop 完成和 `[DONE]` 后用正式 Message 同步全部临时展示。
- `agent.stream.reset` 后重新同步。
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
9. 收到 `agent.loop.completed` 和唯一的 `[DONE]`。
10. 再次刷新。
11. 从 PostgreSQL 按顺序加载且只加载一组 user → assistant(tool_calls) → tool → final assistant Message。

### 17.4 Plan 级验证与回归

P01 必须建立后端统一验证入口，P09 必须在创建前端工程时建立前端统一验证入口。对应入口建立后，后续 Plan 复用以下命令：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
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
- `langchain.agents.create_agent`、应用 Middleware、通用 Tool Registry、Pydantic 参数校验、并行 Tool Handler / 有序结果提交协调器和 Tool Message 持久化可用；Phase 1 不手写 `StateGraph`。
- 一个 Agent Loop 支持至少两次模型调用和一次 Tool Call。
- Agent 由 FastAPI 进程内后台协程运行，不存在 Worker。
- FastAPI 以单实例、单 Uvicorn worker 运行。
- 以 `turns` 作为单次 Agent Loop 的权威执行记录表与只读 Turn API（`GET /api/v1/conversations/{conversation_id}/turns`），不额外引入独立的步骤/事件执行表。
- SSE 事件来自 Redis Stream，而不是直接绑在 LLM HTTP 响应上。
- AI Message SSE `data` 使用标准 `chat.completion.chunk`，Tool 和 Agent Loop 生命周期使用 `agent.*` 事件。
- 流式增量不作为 Message 写入 PostgreSQL；每个完整 assistant/tool Message 按 `sequence_no` 持久化。
- 刷新页面后可以从最后事件 ID 继续接收。
- 最终 assistant Message 在发布终态事件前进入 PostgreSQL，随后 `complete_turn` 将 Turn `completed` 与 Conversation `idle` 原子持久化；致命失败时保留此前完成的 assistant/tool Message。
- 不同用户的数据访问被隔离。
- 生产镜像包含 SPA，`/` 可直接打开应用。
- 所有 API 位于 `/api/*`。
- Phase 1 依赖中不存在 S3、OpenSandbox、OpenAI Responses、Anthropic、Gemini 或任务队列 SDK。
- `docs/plans/phase1/` 中 P01–P12 均已完成各自验收和交接，P02 冻结契约与实现保持一致。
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
- `agent.message.persisted.data` 的 assistant/tool 判别联合结构。
- `[DONE]` 是否以及如何作为带 Redis Stream ID 的事件保存。
- `agent.stream.reset.reason` 的稳定枚举。
- Completion ID 的生成者及其与 Provider ID、Message ID 的映射。
- Redis `XADD` 失败时 Agent Loop、PostgreSQL 状态和客户端恢复的降级语义。
- 锁定版本下 `create_agent.astream()`、多 stream mode、Middleware 和多个 Tool Call 调度的真实行为。

P02 的结论必须同步回本 SPEC 或受版本控制的公共契约文件。P02 Review 未通过时，不得启动依赖这些契约的后续 Plan。
