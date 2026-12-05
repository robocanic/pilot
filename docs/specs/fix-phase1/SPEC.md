# Pilot Phase 1 维护修复规范：引入 Turn 模型与主 Agent Loop 竞态/异常边界修复

> 状态：Implemented（2026-12-05，全部 P01–P07 与 7 项全仓门禁通过）  
> 规范版本：1.0  
> 适用阶段：Phase 1 维护修复（`fix-phase1`）  
> 前置基线：Phase 1（P01–P15）、Phase 1.1（P01–P08）、Phase 1.2（P01）  
> 仓库路线图：`docs/plans/overview.md`

---

## 1. 背景与目标

在完成 Phase 1、Phase 1.1 和 Phase 1.2 之后，对当前主 Agent Loop 端到端链路进行了架构与代码 Review，覆盖范围包括：

- 消息提交与占坑：`backend/app/services/message_submission.py`
- 后台任务生命周期：`backend/app/services/task_registry.py`、`backend/app/services/loop_recovery.py`
- Agent Loop 编排与 Middleware：`backend/app/agent/runner.py`、`backend/app/agent/middleware/*`
- 上下文构建与 Tool 执行：`backend/app/agent/context.py`、`backend/app/agent/tools/*`
- Redis Streams 与 SSE 续接：`backend/app/api/dependencies.py`、`backend/app/services/streaming.py`
- 前端流式状态机：`frontend/src/stores/stream-reducer.ts`、`frontend/src/stores/conversation-stream.ts`

Review 识别出两类核心问题：

1. **架构与分析缺口**：当前模型没有独立的轮次（`Turn`）记录，`agent_status`、`last_error_code`、`agent_started_at`、`agent_finished_at` 全部挂在 `conversations` 表上并会被下一轮覆盖，导致历史轮次成败率、失败归因、TTFT、单轮耗时、模型/Provider 分布与 Token 消耗无法准确统计；同时单对话跨轮复用同一个 Redis Stream Key，引发跨轮串流竞态。
2. **主 Loop 竞态与健壮性缺陷**：包括 `POST /messages` 与 SSE 建连竞态、`persist_final_and_complete` 过早将 PG 置为 `IDLE` 引发的收尾竞态、未处理模型畸形 Tool Call（`invalid_tool_calls`）、关键异常路径缺失日志、全量上下文查询以及优雅退出超时与流尾帧防御。

本规范采用**路线 B**：在领域层与 PostgreSQL 中正式引入 **`Turn`** 实体（修订 Phase 1 SPEC 中“不引入独立轮次/执行记录”的约束），并围绕 `Turn` 一并收口所有 P0/P1 主 Loop 缺陷，为后续数据分析及 Phase 2–5 演进打稳基线。

---

## 2. 核心架构变更：引入 `Turn` 模型（F0）

### 2.1 领域关系

```text
Conversation 1 ── N Turn
Conversation 1 ── 0..1 running Turn（PostgreSQL 部分唯一索引强约束）
User Message 1 ── 1..N Turn（当前阶段保持 1:1，后续可平滑支持 regenerate）
Turn 1 ── 0..N 本轮生成的 assistant / tool Message
Assistant Message 1 ── 0..N Function Tool Call
Function Tool Call 1 ── 1 Tool Message
```

职责边界：
- **`Turn`** 是单次 Agent Loop 执行的权威事实记录与数据分析主表，承载本轮状态机、起止/首字时间、模型配置快照、调用统计、Token 用量与错误归因，**历史 Turn 永不被后续轮次覆盖**。
- **`Conversation`** 继续保留 `agent_status`、`last_error_code`、`last_error_message`、`agent_started_at`、`agent_finished_at` 作为最新状态的物化摘要（与 `Turn` 在同一事务中同步更新），保证现有对话列表/详情接口向后兼容。
- **`Message`** 继续承载对话内容历史，`assistant` / `tool` 消息同时关联 `request_message_id`（触发用户消息）与 `turn_id`（所属执行轮次）。

### 2.2 PostgreSQL Schema 设计（新增 Alembic 迁移）

#### 新增 `turns` 表（继承 `AuditMixin`：`status` 为 `record_status` 软删状态，另含 `created_at`、`updated_at`；**不建物理外键**，引用完整性由事务行锁与应用/Repository 层保障）

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `id` | `BIGINT GENERATED ALWAYS AS IDENTITY` | PK | 全局唯一 `turn_id` |
| `user_id` | `BIGINT` | `NOT NULL` | 租户隔离（逻辑关联 `users.id`，无物理外键） |
| `conversation_id` | `BIGINT` | `NOT NULL` | 所属对话（逻辑关联 `conversations.id`，无物理外键） |
| `turn_no` | `BIGINT` | `NOT NULL`, `> 0` | 会话内单调递增轮次序号（1, 2, 3...） |
| `parent_turn_id` | `BIGINT` | `NULL` | 逻辑关联前一个生效 `Turn`（首轮为 `NULL`；兼容未来任意历史节点回滚重来、树状分支与 Fork 新对话） |
| `request_message_id` | `BIGINT` | `NOT NULL` | 触发本轮的 `user` Message（逻辑关联 `messages.id`，无物理外键，**不建全局唯一约束**以允许重生成） |
| `attempt_no` | `INTEGER` | `NOT NULL DEFAULT 1`, `> 0` | 同一 `request_message_id` 下的第几次生成尝试（当前恒为 1，未来重生成递增） |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | 是否处于当前生效主线（未来重生成/回滚时旧 Turn 置 `FALSE` 保留用于分析，不再进入模型上下文） |
| `final_message_id` | `BIGINT` | `NULL` | 成功结束时的最终 `assistant` Message（逻辑关联 `messages.id`，无物理外键） |
| `turn_status` | `ENUM('running', 'completed', 'failed')` | `NOT NULL` | 本轮执行状态机 |
| `provider` | `VARCHAR(100)` | `NOT NULL` | 本轮实际使用的 Provider 标识 |
| `model` | `VARCHAR(200)` | `NOT NULL` | 本轮实际使用的模型名 |
| `started_at` | `TIMESTAMPTZ` | `NOT NULL` | 本轮开始时间 |
| `first_token_at` | `TIMESTAMPTZ` | `NULL` | 首次收到模型增量内容的时间（用于计算 TTFT；在内存中记录，随终态或落库时持久化，不额外阻塞首 token 推送） |
| `finished_at` | `TIMESTAMPTZ` | `NULL` | 本轮进入终态时间 |
| `model_calls` | `INTEGER` | `NOT NULL DEFAULT 0` | 本轮实际模型调用次数 |
| `tool_calls` | `INTEGER` | `NOT NULL DEFAULT 0` | 本轮实际 Tool 调用次数 |
| `input_tokens` | `BIGINT` | `NULL` | 本轮累计输入 Token（Provider 返回 usage 时记录） |
| `output_tokens` | `BIGINT` | `NULL` | 本轮累计输出 Token（Provider 返回 usage 时记录） |
| `total_tokens` | `BIGINT` | `NULL` | 本轮累计总 Token（Provider 返回 usage 时记录） |
| `error_code` | `VARCHAR(100)` | `NULL` | 失败时的稳定脱敏错误码（`turn_status='failed'` 时非空） |
| `error_message` | `TEXT` | `NULL` | 失败时的脱敏错误文案 |

关键约束与索引：
- `uq_turns_conversation_turn_no`：`UNIQUE (conversation_id, turn_no)`
- `uq_turns_conversation_request_attempt`：`UNIQUE (conversation_id, request_message_id, attempt_no)`
- `uq_turns_active_request_message`：部分唯一索引 `UNIQUE (request_message_id) WHERE status = 'normal' AND is_active = TRUE`（同一 `user` 消息同时最多一条生效 Turn）
- `uq_turns_conversation_running`：部分唯一索引 `UNIQUE (conversation_id) WHERE status = 'normal' AND turn_status = 'running'`（数据库层硬保障同一对话最多一个运行中 Turn）
- `ix_turns_user_conversation_status_turn_no_desc`：`(user_id, conversation_id, status, turn_no DESC)`（用于快速定位当前/最新 Turn）
- `ix_turns_user_conversation_active_parent`：`(user_id, conversation_id, is_active, parent_turn_id)`（用于加载生效主线与未来重生成/回滚定位）
- `ix_turns_analytics_created_status_model`：`(created_at, turn_status, provider, model)`（用于数据分析按时间/状态/模型聚合）
- `ck_turns_terminal_shape`：CHECK 约束保证 `running` 时 `finished_at IS NULL AND error_code IS NULL`；`completed` 时 `finished_at IS NOT NULL AND error_code IS NULL`；`failed` 时 `finished_at IS NOT NULL AND error_code IS NOT NULL`。

#### `messages` 表增量演进与历史数据回填
- `messages` 表新增逻辑关联列 `turn_id BIGINT NULL`（**不建物理外键**）与索引 `(user_id, conversation_id, turn_id, sequence_no)`。
- **放宽 `tool_call_id` 唯一索引范围（面向重新生成避坑）**：将原有 `uq_messages_conversation_tool_call`（`UNIQUE (conversation_id, tool_call_id)`）替换为按 Turn 隔离的 `uq_messages_turn_tool_call`（`UNIQUE (turn_id, tool_call_id) WHERE role = 'tool' AND tool_call_id IS NOT NULL`），避免未来保留失效 Turn 历史时与新 Turn 的同 ID Tool Call 冲突。
- 约束对齐（保持与 `request_message_id` 对称，避免提交用户消息时产生额外回写）：
  - `role = 'user'`：`request_message_id IS NULL` 且 `turn_id IS NULL`（由 `turns.request_message_id` 逻辑关联该 `user` message）。
  - `role IN ('assistant', 'tool')`：`request_message_id IS NOT NULL` 且 `turn_id IS NOT NULL`。
#### 全库统一去物理外键与 ORM 同步
- 本次迁移同步拆除存量表上的全部 4 个物理外键，全库统一为**逻辑关联 + 事务行锁 + 应用/Repository 校验**，后续阶段新建表亦遵守无物理外键规范：
  - `conversations`：删除 `fk_conversations_user_id_users`
  - `messages`：删除 `fk_messages_user_id_users`、`fk_messages_conversation_id_conversations`、`fk_messages_request_message_id_messages`
- SQLAlchemy ORM 模型（`Conversation`、`Message`、`User`）同步移除 `ForeignKey(...)` 声明；对保留的 `relationship(...)` 补充显式 `primaryjoin`（或清理未使用的关系声明），确保 ORM mapper 初始化不依赖物理外键元数据。
- **历史数据迁移**：Alembic 迁移需把已有历史对话中的每条 `user` message 按 `sequence_no` 顺序回填为对应 `turns` 记录（依次生成 `turn_no`、链式回填 `parent_turn_id`、`attempt_no = 1`、`is_active = TRUE`），并把关联 `assistant`/`tool` message 的 `turn_id` 回填完整，再启用 `NOT NULL` CHECK 约束与 `uq_messages_turn_tool_call`。
- **软删一致性**：`ConversationRepository.soft_delete_with_messages` 同步将对应 `turns` 置为 `status = 'deleted'`。

### 2.3 运行时、协议与前端实时 Token 展示
- `AgentExecutionContext` 扩展为 `(user_id, conversation_id, request_message_id, turn_id)`。
- `ConversationStreamState` 增加 `turn_id: int | None`（指向当前最新生效 Turn）。
- `POST /api/v1/conversations/{id}/messages` 在同一事务中完成：`user` message 落库 → 创建 `Turn(turn_status=running, parent_turn_id=上一条生效 Turn id, attempt_no=1, is_active=TRUE)` → 同步 `Conversation(agent_status=running)`；响应与 SSE `AgentEventEnvelope` 增量附带 `turn_id`（向后兼容扩展，并同步冻结至 `docs/contracts/phase1/`）。
- **上下文边界与生效主线过滤**：`load_context(context)` 只加载 `sequence_no <= request_message.sequence_no` 的历史消息，且 `assistant` / `tool` 消息仅加载所属 `Turn` 为 `status = 'normal' AND is_active = TRUE` 的记录，确保未来引入任意节点重新生成/回滚时不会把废弃或后续轮次带入模型上下文。
- **Token Usage 采集（`stream_usage`）与端到端实时展示**：
  - 在 `ProviderProfileCapabilities`（`backend/app/agent/providers/profiles.py`）新增 `supports_stream_usage: bool`：`openai`、`deepseek`、`qwen` 默认 `True`，`custom` 默认 `False`。
  - 在 `llm` 配置下新增可选字段 `stream_usage: bool | None = None`（`None` 时跟随所选 Profile 默认值；显式配置 `true` / `false` 时覆盖 Profile 默认值，便于使用 `custom` 对接支持 `stream_options.include_usage` 的代理网关）。
  - `OpenAIChatCompletionsAdapter.create_model` 按生效后的 `stream_usage` 传参；同时确保开启后流尾仅含 `usage`、无文本/工具增量的 chunk 不会触发 `_to_openai_chunk` 异常或污染 `completion_window`。
  - 每次模型调用完成后，若 `AIMessage.usage_metadata` 存在，将其 `input_tokens`、`output_tokens`、`total_tokens` 实时累加到当前 `Turn`（内存 + 数据库同步更新，同一 Turn 内多次模型调用求和）；若 Provider 未返回 usage，则对应列保持 `NULL`。
  - **SSE 实时透出**：在 `agent.message.persisted`（`message_kind == "assistant"`）、`agent.loop.completed` 以及已消耗过 Token 的 `agent.loop.failed` 事件中附带可选 `usage: { input_tokens, output_tokens, total_tokens } | None`（表示当前 Turn 截至此刻的累计 Token 用量）。
  - **历史用量读取（HTTP API）**：提供只读查询获取对话内各生效 `Turn` 的元数据与累计 `usage`（例如 `GET /api/v1/conversations/{conversation_id}/turns` 或在对话详情/列表返回聚合用量，具体契约在 contracts 修订阶段冻结），确保刷新页面后每轮与对话累计 Token 用量可完整恢复。
  - **前端 UI 实时展示**：`stream-reducer` 与 Store 跟踪每轮实时及历史 `usage`，在每轮回复组（`AppAgentLoop`）底部及对话工作区展示当前轮次/对话已花费的 Tokens（遵守语义 CSS Token、无障碍可读规范；当 `usage` 为 `null` 时优雅隐藏，不显示 `0` 误导用户）。

---

## 3. 主 Loop 缺陷清单与修复设计

### F1（P0）：`POST /messages` 与 SSE 建连之间的冷启动与跨轮串流竞态

#### 涉及位置
- `backend/app/services/message_submission.py`（`submit`）
- `backend/app/api/dependencies.py`（`TaskScopedRedisAgentEventSink`、`RepositoryConversationStreamAccess`）
- `backend/app/services/streaming.py`（`ConversationStreamingService._stream`、`_stream_key`）
- `frontend/src/stores/stream-reducer.ts`（`applyReset`、`assertEnvelopeMatchesState`）
- `frontend/src/stores/conversation-stream.ts`（`submitMessage`、`handleCorruptEvent`、`inputEnabled`）

#### 现象与根因
1. `POST /api/v1/conversations/{id}/messages` 在 PG 提交后通过 `asyncio.create_task` 调度后台协程即刻返回 202；清理上一轮 Redis Stream（`clear()`）和写入首条 `agent.loop.started` 都发生在后台协程之后。
2. 跨轮复用同一个 Redis Key `conversation:{conversation_id}:events`，且 `ConversationStreamingService._stream` 在入口看到 `store.first_id() is None` 立即发送 `agent.stream.reset (stream_missing)` 并关闭流：
   - **首轮 / 清理间隙竞态**：SSE 先于 `xadd(LOOP_STARTED)` 到达 → 误发 `STREAM_RESET(stream_missing)`。
   - **次轮串流竞态**：SSE 先于 `clear()` 到达 → 读到上一轮残留事件 → 前端 `assertEnvelopeMatchesState` 抛出 `ValidationError` → 触发 `handleCorruptEvent` 关闭流。
3. **前端锁死连锁后果**：前端进入 `reset` 态后只执行 `reload_messages` 和 `close_stream`，未刷新 Conversation 的 `agent_status`，导致本地 `conversations.current.agent_status` 仍停留在 `"running"`，输入框永久锁死直到用户手动刷新页面。

#### 修复要求
1. **Redis Stream Key 按 `turn_id` 隔离**：
   - 将 Stream Key 改为 `conversation:{conversation_id}:turn:{turn_id}:events`，依赖 TTL 自然过期，**彻底删除跨轮 `clear()` 逻辑**，从根源消除跨轮旧事件串流。
   - SSE 端点依据当前最新正常 `Turn`（`state.turn_id`）定位对应的 Stream Key（可选支持校验传入的 `turn_id`，避免前端订阅与后端最新 Turn 错位）。
2. **SSE 建连允许流冷启动等待**：
   - 当 `state.agent_status is AgentStatus.RUNNING`、`cursor == ZERO_STREAM_ID` 且 `first_id is None` 时，**不得立刻返回 `STREAM_RESET(stream_missing)`**，应进入 `XREAD BLOCK` 循环等待该 `turn_id` 的首条事件到达；在心跳轮询中复核该 `Turn` 的 PostgreSQL 状态，仅当 Turn 已进入终态且流缺失、或超过冷启动阈值仍无任何事件时才发出对应 `STREAM_RESET`。
   - 保留“非 `0-0` 游标但 Stream 缺失”的严格 `STREAM_MISSING` 语义。
3. **前端 `reset` / `corrupt_event` 恢复闭环**：
   - 前端进入 `reset` 或 `corrupt_event` 后，除 `reload_messages` 外必须同步刷新当前 Conversation 详情以更新真实 `agent_status`，避免输入框被永久锁死。
   - 若刷新后 Conversation 仍为 `running`，应提供清晰的恢复路径（例如可控重连或明确提示），不得陷入既无流式输出又禁用输入的僵死状态。

---

### F2（P0）：`persist_final_and_complete` 过早将 PG 置为 `IDLE` 引发的收尾竞态 & Middleware 逆序隐患

#### 涉及位置
- `backend/app/agent/middleware/message_persistence.py`（`MessagePersistenceMiddleware.aafter_model`、`RepositoryMessagePersistence`）
- `backend/app/agent/runner.py`（`AgentRunner.run`、`middleware=(limits, persistence, tool_execution)`）
- `backend/app/services/task_registry.py`（`TaskRegistry.start`、`_on_done`）
- `backend/app/services/streaming.py`（`ConversationStreamingService._stream`）

#### 现象与根因
1. 当前 `MessagePersistenceMiddleware.aafter_model` 在收到无 `tool_calls` 的最终 `AIMessage` 时直接调用 `persist_final_and_complete()`，**在 graph 尚未退出、Redis 尚未写入 `agent.loop.completed` / `[DONE]`、`TaskRegistry` 尚未释放 `conversation_id` 槽位之前**，就把 PG 改成了 `IDLE`：
   - **SSE 误报 `TERMINAL_STREAM_MISSING`**：PG 已 `IDLE` 但 Redis 尾帧尚未写入时，SSE 状态检查误判为终态流缺失并触发 `STREAM_RESET`。
   - **下一轮提交撞上 `AgentLoopBusyError`（503）**：PG 已 `IDLE` 后紧接着的新消息提交会在 PG 成功落库并标为 `RUNNING`，随后调 `TaskRegistry.start()` 撞上尚未退出的前一个 Task，新消息被 `_repair_launch_failure` 标为 `FAILED` 并返回 HTTP 503。
2. **Middleware 逆序隐性陷阱**：`langchain.agents.create_agent` 对 `after_model` 采用**逆序执行**（实际执行顺序为 `model → persistence.aafter_model → limits.aafter_model`）。若未来在 `persistence` 前增加任何会在 `after_model` 拦截/校验最终回复的 Middleware，`persistence` 会先一步提交终态 `IDLE`。

#### 修复要求
1. **统一在 graph 正常完成边界闭合 `Turn` 与 `Conversation`**：
   - 在 `aafter_model` 中，确保 `LimitMiddleware` 先于 `MessagePersistenceMiddleware` 执行校验（明确固定并测试 `create_agent` 中 `awrap_model_call` 正序、`aafter_model` 逆序的真实顺序）。
   - 将“最终 `Turn` 标记为 `completed` + `Conversation` 标记为 `idle`”与“写入 `agent.loop.completed` / `[DONE]`”以及“`TaskRegistry` 释放槽位”的顺序严格对齐：
     - 避免在写入终态事件之前把对外可见状态提前切到 `IDLE` 而引发 SSE 误报 `TERMINAL_STREAM_MISSING`（或在 SSE 侧结合 `turn_id` 对正在收尾的终态做确定性处理）；
     - `TaskRegistry` 的槽位释放与 `Conversation` / `Turn` 终态提交之间不得出现“PG 已允许新 Turn 创建但 `TaskRegistry` 仍因旧收尾 Task 拒收”的 503 窗口（可通过让 `TaskRegistry` 显式按 `turn_id` 追踪并在终态提交前释放活跃占位，或等待收尾完成来消除）。

---

### F3（P0）：未处理模型畸形 Tool Call（`AIMessage.invalid_tool_calls`）

#### 涉及位置
- `backend/app/agent/middleware/message_persistence.py`（`MessagePersistenceMiddleware.aafter_model`）
- `backend/app/agent/middleware/tool_execution.py`（`ToolExecutionMiddleware`）
- `backend/app/agent/runner.py`（`_to_openai_chunk`）

#### 现象与根因
当 OpenAI-compatible 模型返回格式损坏或被截断的 `function.arguments` JSON 时，流式阶段 `_to_openai_chunk` 已把 `tool_call_chunks` 推送给前端，但 LangChain 聚合最终 `AIMessage` 时会将其归入 `message.invalid_tool_calls` 而非 `message.tool_calls`。当前代码完全未检查 `invalid_tool_calls`：
- 仅含非法调用且无文本：走入最终回复分支后因 `content is None and not tool_calls` 抛出内部异常，返回笼统的 `agent_execution_failed`；
- 含过渡文本 + 非法调用：**静默忽略非法调用**，把过渡文本当作最终答案落库并结束 Turn；
- 混合合法与非法调用：非法调用在前端流式卡片出现后静默消失，无持久化记录与错误结果。

#### 修复要求（已定案：方案 A，可自愈）
必须显式拦截并处理非空的 `message.invalid_tool_calls`：
1. 若 `invalid_tool_calls` 中的条目具备合法 `id` 与 `name`，将其纳入该轮 `assistant` 消息的 `tool_calls` 持久化（保留原始参数文本），并由 `ToolExecutionMiddleware` / `ToolExecutor` 直接产出 `ToolErrorCode.INVALID_ARGUMENTS` 的 `ToolMessage` 持久化、发射对应 `agent.message.persisted` + `agent.tool.failed` 事件并回传模型，允许模型在下一轮自行修正参数；
2. 当同一轮 `AIMessage` 同时包含合法 `tool_calls` 与可归并的 `invalid_tool_calls` 时，保持原调用顺序统一纳入本轮 Tool 批次处理，确保每个已推送给前端的 Tool Call 都有确定性的落库记录和终态事件；
3. 仅当某条 `invalid_tool_calls` 连 `id` 或 `name` 都缺失、无法构造合法 Tool Call 与匹配 `ToolMessage` 时，立即抛出稳定错误码 `agent_invalid_tool_call`，经 `fail_and_repair` 闭合 Turn 并发送 `agent.loop.failed`，禁止静默当作最终回复结束。

---

### F4（P1）：主 Loop 关键异常路径补齐脱敏结构化日志

#### 涉及位置
- `backend/app/agent/runner.py`（`AgentRunner.run`、`_OutboundWriter.append`）
- `backend/app/agent/tools/executor.py`（`ToolExecutor.execute`）

#### 现象与根因
- `AgentRunner.run` 致命异常分支仅映射脱敏错误码，未写服务端日志；
- `_OutboundWriter.append` Redis 降级时静默置位 `self.degraded = True`，无 `warning` 日志；
- `ToolExecutor.execute` 捕获未知异常直接返回 `execution_failed`，无服务端错误日志。

#### 修复要求
1. 上述三处补齐标准 `logging` 结构化日志，统一附带 `conversation_id`、`turn_id`、`request_message_id`、`error_code`、`exception_type`（工具日志另含 `tool_call_id`、`tool_name`）；`_OutboundWriter` 仅在首次进入降级时记一次 `warning`。
2. 严格遵守安全红线：日志严禁包含 API Key、Session/CSRF Token、`Authorization`、完整用户/模型正文、未脱敏 Tool 参数/返回值或原始 Provider 私有状态。

---

### F5（P1）：上下文加载与启动恢复查询优化

#### 涉及位置
- `backend/app/services/loop_recovery.py`（`LoopRecoveryService`）
- `backend/app/agent/middleware/message_persistence.py`（`RepositoryMessagePersistence.load_context`）
- `backend/app/db/repositories/messages.py`、`backend/app/db/repositories/turns.py`

#### 现象与根因
1. `LoopRecoveryService` 启动恢复时需为每个 stale running conversation 全量正序分页扫描 `messages` 找最后一条 `user` 消息；引入 `turns` 表后，启动恢复可直接按 `turn_status = 'running'` 定位精确的 `(turn_id, request_message_id)`，无需再扫消息表！
2. `RepositoryMessagePersistence.load_context` 每轮从 `sequence_no = 0` 全量分页拉取整个对话历史，再由 `build_context` 仅保留末尾 `context_message_limit` 条（默认 200）。

#### 修复要求
1. `LoopRecoveryService` 改为直接查询 `turns` 表中 `status = 'normal' AND turn_status = 'running'` 的记录，精确获取 `turn_id` 与 `request_message_id` 执行 `fail_and_repair`（同时兼容检查存在 `agent_status='running'` 但无对应 running Turn 的异常脏数据）。
2. 优化 `RepositoryMessagePersistence.load_context`：从末尾按 `sequence_no DESC` 加载有界窗口并回溯至完整 tool-call 分组边界，避免长对话每轮全量扫表，同时保留 `build_context` 的完整顺序与分组一致性校验。

---

### F6（P1）：优雅退出超时与 `chunk_position == "last"` 防御性处理

#### 涉及位置
- `backend/app/agent/runner.py`（`chunk_position == "last"` 分支、`_repair_cancelled`）
- `backend/app/services/task_registry.py`（`TaskRegistry.shutdown`）

#### 修复要求
1. **防御性处理 `chunk_position == "last"`**：在结束 `completion_window` 前先调用 `_to_openai_chunk(...)`，若该尾帧携带有效 `content`、`tool_call_chunks` 或 `finish_reason` 则先发出再 `finish(message.id)`。
2. **优雅退出有界超时**：为 `TaskRegistry.shutdown()` 与 `_repair_cancelled()` 增加有界超时（超时记录日志后放行退出，由下次启动的 `LoopRecoveryService` 兜底修复）。
3. **不设 Loop 级墙钟总超时**：单轮运行约束由单次模型请求超时、单 Tool 自定义/默认超时以及 `max_model_calls_per_loop` / `max_tool_calls_per_loop` 共同负责，避免误杀长推理或长步骤合法任务。

---

### F7（P2）：消除隐式 `current_task()` Sink 绑定与 Tool 旁路冗余

#### 涉及位置
- `backend/app/api/dependencies.py`（`TaskScopedRedisAgentEventSink`）
- `backend/app/agent/contracts.py`（`BaseAgentEventSink` / 工厂接口）
- `backend/app/agent/tools/registry.py`（`ToolRegistry._as_langchain_tool`）

#### 修复要求
1. 借 F0/F1 将 Stream Key 改为按 `(conversation_id, turn_id)` 隔离的契机，将 `TaskScopedRedisAgentEventSink`（依赖 `asyncio.current_task()` 和窥探首条事件）重构为显式的 `BaseAgentEventSinkFactory.for_context(context: AgentExecutionContext) -> BaseAgentEventSink`。
2. `ToolRegistry._as_langchain_tool` 中被 `ToolExecutionMiddleware`（`del handler`）完全旁路的 `invoke` 闭包改为显式 schema-only stub（若被绕过中间件直接调用则报错），避免后续维护误改死路径。

---

## 4. 非目标（Non-Goals）

以下事项明确**不在**本次 `fix-phase1` 范围内：

- 不新增 Phase 2（`set_todos` / 右侧待办面板）、Phase 3（`persist_artifact` / S3）、Phase 4（OpenSandbox）的任何业务能力。
- 不实现面向用户的“重新生成（Regenerate）”交互按钮、“编辑历史消息回滚/分叉”接口、“取消生成（Cancel API）”或独立后台“数据分析看板页面”——本次仅把 `turns` 事实表结构、生效主线查询约束与页面实时 Token 展示做到位，为后续平滑演进铺路。
- 不实现基于 Token 计数的上下文压缩/摘要（属于 Phase 5）。
- 不改造为多模态 / Content Blocks 协议（属于 Phase 5 多 Provider 阶段）。
- 不改变并行 Tool 按 `index` 有序落库的既有契约（待 Phase 4 引入长耗时 Sandbox 命令前再评估）。

---

## 5. 契约影响与受控修订清单

实施前必须先对受影响的 Phase 1 规范与冻结契约进行受控修订：

| 变更项 | 受影响文档 | 需冻结的修订点 |
| --- | --- | --- |
| F0 | `docs/specs/phase1/SPEC.md`、`docs/contracts/phase1/decisions.md`、`docs/contracts/phase1/http-golden.json`、`docs/contracts/phase1/sse-golden.json`、`backend/config.example.yaml` | 修订 Phase 1“不引入独立轮次记录”与物理外键约定，明确 `Turn` 表结构（含 `parent_turn_id`、`attempt_no`、`is_active`）、全库无物理外键、`uq_messages_turn_tool_call`、生效主线上下文过滤、HTTP/SSE 中 `turn_id` 与 `usage` 增量字段及只读查询契约；冻结 `supports_stream_usage` Profile 默认值与 `llm.stream_usage` 覆写配置 |
| F1 | `docs/specs/phase1/SPEC.md`、`docs/contracts/phase1/decisions.md` | Redis Stream Key 变更为 `conversation:{conversation_id}:turn:{turn_id}:events`；`RUNNING` + `0-0` 冷启动等待规则；前端 `STREAM_RESET` 后的 Conversation 状态刷新要求 |
| F2 | `docs/contracts/phase1/decisions.md` | `Turn` 终态提交、终态 SSE 事件写入与 `TaskRegistry` 释放的严格顺序约束 |
| F3 | `docs/contracts/phase1/decisions.md` | 冻结 `invalid_tool_calls` 方案 A：合法 `id`/`name` 转为 `invalid_arguments` `ToolMessage` 回传自愈，缺失 `id`/`name` 以 `agent_invalid_tool_call` 终止 |

---

## 6. 完成定义（Definition of Done）

所有异步竞态与数据库约束必须使用**真实 PostgreSQL、真实 Redis 与 `asyncio.Event`/barrier** 确定性证明（禁止用固定 `sleep` 猜测时序）：

1. **F0（`Turn` 模型与迁移）**：
   - Alembic 迁移可从 Phase 1.1 head 干净升级、拆除存量 4 个物理外键、将 `tool_call_id` 唯一索引切换为按 `turn_id` 隔离，并正确回填历史 `turns`（含链式 `parent_turn_id`）与 `messages.turn_id`，且升级后数据库 `pg_constraint` 中 `contype = 'f'` 为空；
   - PostgreSQL 部分唯一索引 `uq_turns_conversation_running` 与 `uq_turns_active_request_message` 经并发测试验证；
   - 连续多轮（含“第 1 轮失败 + 第 2 轮成功”）后，历史失败 `Turn` 的 `turn_status`、`error_code`、`started_at`、`finished_at`、`provider`、`model`、`model_calls`、`tool_calls` 完整保留且不被覆盖；成功 Turn 记录 `first_token_at` 与 `final_message_id`；`load_context` 经测试验证仅加载 `sequence_no <= request_message.sequence_no` 且 `is_active = TRUE` 的主线消息；
   - 软删除对话同步软删除其 `turns` 与 `messages`；
   - 单测与前端组件测试验证 `supports_stream_usage`（`openai` / `deepseek` / `qwen` 默认 `True`，`custom` 默认 `False`）、`llm.stream_usage` 显式覆写、流尾纯 usage chunk 安全忽略、多轮模型调用的 `usage_metadata` 累加落库，以及 SSE 实时透出 + 前端页面实时与刷新后展示 Token 花费（`usage` 为 `null` 时优雅隐藏）。
2. **F1（`turn_id` 流隔离与冷启动）**：
   - 使用 barrier 固定“SSE 在首条事件写入前到达”和“第 2 轮 SSE 在第 1 轮流尚未过期时到达”两个时序，验证均不误发 `STREAM_RESET` 且不串读旧 Turn 事件；
   - 前端单测验证收到 `STREAM_RESET` / `corrupt_event` 后会刷新 Conversation 状态，不再锁死输入框。
3. **F2（终态时序与 Middleware 顺序）**：
   - 使用 barrier 固定收尾时间窗，验证不会误报 `TERMINAL_STREAM_MISSING`，且紧邻的下一轮提交不会撞上 `AgentLoopBusyError` / 503；
   - 单测显式验证 `LimitMiddleware` 与 `MessagePersistenceMiddleware` 的 `after_model` 真实执行顺序。
4. **F3（畸形 Tool Call）**：
   - 脚本化模型覆盖“仅非法 Tool Call”“文本 + 非法 Tool Call”“合法 + 非法混合 Tool Call”，均按冻结方案处理，无静默丢弃或悬空 Tool Call。
5. **F4–F7（日志、查询、超时与清理）**：
   - `caplog` 验证致命异常、Redis 降级与 Tool 异常均输出脱敏结构化日志；
   - 真实 PostgreSQL 验证 `LoopRecoveryService` 基于 `turns` 恢复以及窗口化 `load_context` 的完整性；
   - 验证 `chunk_position == "last"` 携带文本或 `finish_reason` 时不丢尾帧、`TaskRegistry.shutdown()` 有界超时退出；
   - 验证 `BaseAgentEventSinkFactory` 替换隐式 `current_task()` 绑定。
6. **全仓回归门禁**：
   - `uv run ruff check backend`
   - `uv run mypy backend/app`
   - `uv run pytest`
   - `pnpm --dir frontend typecheck`
   - `pnpm --dir frontend test`
   - `pnpm --dir frontend build`
   - Playwright E2E（覆盖连续多轮对话、刷新恢复与异常恢复）。

---

## 7. 后续阶段架构备忘（供 Phase 2–5 参考，本次不实现）

1. **Phase 2（Agent 待办）**：将 `AgentRunner` 当前静态 `system_prompt: str` 演进为按 `AgentExecutionContext` 动态构建上下文的装配器，以便每轮注入当前对话待办。
2. **Phase 4（OpenSandbox）**：基于 `Turn` 扩展用户主动取消（`POST /conversations/{id}/turns/{turn_id}/cancel`），并重新评估并行 Tool 按数组顺序提交与实时 UI 反馈的权衡。
3. **Phase 5（多 Provider、可观测性与上下文管理）**：将 `message.content` 的 `str` 假设下沉到 `BaseChatModelAdapter` 归一化层以支持 content blocks；基于 `turns` 表与 OpenTelemetry 建立完整评测/成本分析看板；引入基于 Token 预算的上下文裁剪与压缩。
