# 麦芽（Mera） Phase 1 维护修复规范：Turn 模型、主 Agent Loop 竞态修复与 Turn-First 协议重构

> 状态：Implemented（2026-12-05，v1.0 F0–F7 / P01–P07 与 v2.0 F8 / P08–P12 及全仓 7 项门禁全部通过）  
> 规范版本：2.0  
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

> **v2.0 修订提示**：本节记录 v1.0（P01–P07）阶段保持向后兼容的过渡性契约；由于项目尚未上线，v2.0 的 **第 8 节（F8：Turn-First 对话协议与前端重构）** 将对 HTTP 路由、轮次分页、SSE 路由、会话级总 Token 展示与前端 Store 做进一步彻底收口，二者冲突处以 **第 8 节（F8）** 为准。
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

---

## 8. v2.0 增量收口：Turn-First 对话协议与前端重构（F8）

### 8.1 背景与目标

v1.0（P01–P07）在后端引入了 `turns` 表并收口了主 Loop 竞态，但为了向后兼容 Phase 1 仍保留了“平铺消息 + 旁路 Turn 补丁”的混合形态，存在以下不合理之处：

1. **读写模型割裂**：打开会话需请求 `GET /conversations/{id}` + 循环升序全量 `GET /messages` + 无分页 `GET /turns`，前端按 `request_message_id` 临时拼装轮次，与未来多 attempt Regenerate 冲突。
2. **升序全量拉取不可扩展**：前端从 `sequence_no = 1` 死循环 `loadAll()` 全量拉取；按消息条数倒序分页会拦腰切碎单轮工具调用。
3. **终态全量重拉**：每轮 `[DONE]` / `agent.loop.failed` 后都触发全量重拉整个会话的 `messages` 和 `turns`。
4. **SSE 路由与底层存储脱节**：Redis 已按 `turn_id` 隔离，但 HTTP 路由仍是会话级 `GET /conversations/{id}/events`，刷新恢复需靠猜最后一条 `user` 消息。
5. **两步建会话易留空会话垃圾**：草稿页先 `POST /conversations` 建空 `"新对话"` 再发消息改标题。
6. **失败状态展示与轮次脱节**：错误提示挂在会话顶部全局 Banner，而非失败的那一轮 `Turn` 卡片下方。
7. **`sessionStorage` 快照冗余**：每来一个 token chunk 都要序列化写入 `sessionStorage`，与按 `turn_id` 隔离的 Redis Stream 重放职责重叠。

因项目尚未上线、无历史客户端兼容包袱，本节（**F8**）将以上 7 点一次性彻底收口。

#### 目标（Goals）
- 前端合并为单一 `useTurnStore`（彻底删除旧平铺 `useMessageStore` 与 `sessionStorage` 快照 `snapshot.ts`）。
- 实现 **按轮次倒序分页**（`GET /api/v1/conversations/{id}/turns` 默认最近 20 轮，每轮内嵌 `user_message` + `final_message` 保证首屏即刻渲染且不含大体积中间步骤）；前端在每次 `GET /turns` 返回后**紧接着发 1 次批量请求** `GET /api/v1/conversations/{id}/messages?turn_id=...` 补齐本页所有轮次的步骤消息（零 N+1、折叠面板点开即看无等待）。
- **统一发起对话入口**：复用 `POST /api/v1/conversations`（可选 `conversation_id`），彻底取消“空会话”创建与 `POST .../messages`。
- **SSE 按 `turn_id` 显式寻址**：`GET /api/v1/conversations/{conversation_id}/turns/{turn_id}/events`，正常结束与失败均**原地收敛当前 `Turn`**（零全量重载），仅 `stream.reset` 时同步单轮。
- 失败错误内联展示在对应失败 `Turn` 卡片下方；仅展示每轮自身 Token 用量，移除会话顶部的全会话累计 Token 展示与后端 `total_usage` 聚合查询。

#### 非目标与反目标（Non-Goals / Anti-Goals）
- 不修改 `conversations` 表结构与 `agent_status` 枚举（保留 `idle` / `running` / `failed` 与 `last_error_*` 列）。
- 不在本阶段实现 Regenerate / Rewind / 分支切换 UI 或并行 side chat；不引入物理外键。
- 禁止保留旧 `POST /conversations/{id}/messages`、不带 `turn_id` 的平铺 `GET /messages` 或会话级 `GET /conversations/{id}/events`。
- 禁止在 `GET /turns` 列表返回中间步骤正文或执行全会话 `SUM` 聚合；禁止前端产生按轮 N+1 拉取；禁止在 `[DONE]` / `agent.loop.failed` 触发全量重拉。

### 8.2 备选方案对比与已确认决策

| 方案 | 概述 | 取舍 |
| --- | --- | --- |
| **方案 A：彻底 Turn-First 架构（已选定）** | `POST /conversations` 统一发起新对话与续轮；`GET /turns` 倒序分页返回元数据 + `user_message` + `final_message`；紧接单次批量 `GET /messages?turn_id=...` 补齐本页步骤消息；`GET .../turns/{turn_id}/events` 按轮 SSE；单一 `useTurnStore`、删 `sessionStorage` 快照、错误内联到失败 `Turn` 卡片。 | 兼顾列表轻量、首屏快、点开工具零延迟、无 N+1、入口统一与未来多 attempt/side chat 扩展。 |
| 方案 B：仅改读路径为 Turn 分页 | 只改造 `GET /turns`，保留两步建会话、会话级 `/events`、`sessionStorage` 快照和全局失败 Banner。 | 改动少约 35%，但遗留 4 项坏味道后续仍需二次改契约。 |
| 方案 C：平铺 `GET /messages` 倒序对齐轮边界 | 维持双接口拉取，仅后端倒序补齐整轮。 | 未解决前端 `request_message_id` 拼装与多 attempt 冲突。 |

**已确认的用户决策**：
1. 选定 **方案 A**，并合并进 `fix-phase1`（不单独另起 Phase）。
2. **`conversations` 表结构不变**：保留 `conversations` 表字段及 `agent_status` 枚举，前端把错误信息改挂到失败 `Turn` 卡片下方。
3. **彻底取消空会话并统一入口**：复用 `POST /api/v1/conversations`（可选 `conversation_id`），移除 `POST /conversations/{id}/messages`。
4. **轮次列表与步骤消息分离 + 前端自动紧接批量拉取**：`GET /turns` 仅带 `user_message` + `final_message`；前端拿到 `turns` 列表后立即发 1 次批量 `GET /messages?turn_id=...` 补齐该页步骤消息。
5. **SSE 按 `turn_id` 寻址**：`GET /api/v1/conversations/{conversation_id}/turns/{turn_id}/events`。
6. **仅展示单轮 Token 用量**：移除会话顶部的全会话累计 Token 展示与 `TurnListResponse.total_usage`。

### 8.3 数据库迁移变更（新增 1 个可逆 Alembic 迁移，无物理外键）

1. **`conversations` 表**：无结构变更。
2. **`messages` 表 — 收紧 `client_message_id` 幂等唯一索引**：
   - 删除 `uq_messages_user_conversation_client_message (user_id, conversation_id, client_message_id)`。
   - 新建用户级唯一索引：
     ```sql
     CREATE UNIQUE INDEX uq_messages_user_client_message
     ON messages (user_id, client_message_id)
     WHERE client_message_id IS NOT NULL;
     ```
   - 保持 `user` 消息 `turn_id IS NULL`、`request_message_id IS NULL`（由 `turns.request_message_id` 指向，兼容未来多 attempt Regenerate）。
3. **`turns` 表 — 新增活跃轮次倒序分页部分索引**：
   ```sql
   CREATE INDEX ix_turns_active_conversation_turn_no_desc
   ON turns (user_id, conversation_id, turn_no DESC)
   WHERE status = 'normal' AND is_active = TRUE;
   ```
4. **`downgrade()`** 必须完整可逆（还原旧索引、删除新索引）。

### 8.4 公共 HTTP 契约（受控修订 `docs/contracts/phase1/`）

#### 移除的旧路由
- ~~`POST /api/v1/conversations/{conversation_id}/messages`~~
- ~~`GET /api/v1/conversations/{conversation_id}/events`~~

#### 最终路由表

| Method | Path | 状态码 | 职责 |
| --- | --- | --- | --- |
| `GET` | `/api/v1/conversations` | `200` | 分页列出当前用户未删除会话（`ConversationListResponse` 不变） |
| `POST` | `/api/v1/conversations` | `202` | **统一发起对话入口**：无 `conversation_id` 原子建会话+首轮，有 `conversation_id` 向已有会话发起新轮 |
| `GET` | `/api/v1/conversations/{conversation_id}` | `200` | 获取会话详情（去掉 `events_url`，新增 `active_turn_id`） |
| `PATCH` | `/api/v1/conversations/{conversation_id}` | `200` | 重命名会话（响应随 `ConversationResponse` 同步） |
| `DELETE` | `/api/v1/conversations/{conversation_id}` | `204` | 软删除会话及关联 `turns`/`messages`（不变） |
| `GET` | `/api/v1/conversations/{conversation_id}/turns` | `200` | 按 `turn_no` 倒序分页查询活跃轮次（内嵌 `user_message` + `final_message` + `active_turn_id`，不含中间步骤与 `total_usage`） |
| `GET` | `/api/v1/conversations/{conversation_id}/turns/{turn_id}` | `200` | 获取单轮摘要（用于 `stream.reset` 兜底） |
| `GET` | `/api/v1/conversations/{conversation_id}/messages` | `200` | 按必填 `turn_id` 列表（`?turn_id=...`，1..50 个）批量查询步骤消息（`assistant` / `tool`） |
| `GET` | `/api/v1/conversations/{conversation_id}/turns/{turn_id}/events` | `200` (SSE) | 订阅指定 `Turn` 的可续接 SSE 事件流 |

#### 核心 Schema 要点
- **`ConversationResponse`**：删除 `events_url`，新增 `active_turn_id: EntityId | None`（单条 `LEFT JOIN LATERAL` 查询保证与 `agent_status` 同一 MVCC 快照），保留 `agent_status` 与 `last_error`。
- **`TurnUserMessageResponse`**：`{ id, sequence_no, role: "user", content, created_at }`。
- **`TurnStepMessageResponse`**：`{ id, turn_id, sequence_no, role: "assistant" | "tool", content, tool_calls, tool_call_id, created_at }`（校验规则同现有 `PublicMessage`；作为 `final_message` 时 `role = "assistant"` 且 `tool_calls = null`）。
- **`TurnResponse`**：保留既有元字段 + `events_url: "/api/v1/conversations/{cid}/turns/{id}/events"` + `user_message: TurnUserMessageResponse` + `final_message: TurnStepMessageResponse | null`。
- **`POST /api/v1/conversations`**（请求 `ConversationSubmitRequest`，响应 `202 TurnSubmissionResponse { conversation, turn }`）：
  - 字段：`conversation_id: EntityId | None = None`、`content: str`（非空且 `<= max_message_length`）、`client_message_id: UUID`、`title: str | None = None`。
  - 若同时传入非空 `conversation_id` 与非空 `title`，边界校验返回 `422`。
  - **新建分支（`conversation_id is None`）**：锁 `User` → 查 `(user_id, client_message_id)`（属于正常会话且 `sequence_no == 1` → 幂等 `202` 不重发；属于已删会话或 `sequence_no != 1` → `409 client_message_id_conflict`）→ 查并发配额（`429`）→ 单事务建 `Conversation`（`running`，标题未传时取 `content` 前 80 字符）+ `user` `Message`（`seq=1`）+ `Turn`（`turn_no=1`, `running`）→ 提交后启动 Loop（失败则修复并返回 `503`）。
  - **续轮分支（`conversation_id is not None`）**：锁 `User` → 锁 `Conversation`（缺失 `404`）→ 查 `(user_id, client_message_id)`（同会话正常消息 → 幂等 `202` 不重发；跨会话或已删 → `409 client_message_id_conflict`）→ 忙检查（`409 conversation_agent_busy`）→ 配额检查（`429`）→ 单事务插 `user` `Message` + `Turn` + `mark_running` → 提交后启动 Loop（失败则修复并返回 `503`）。
- **`GET /api/v1/conversations/{conversation_id}/turns`**：
  - Query：`cursor: str | None`（SHA-256 不透明游标 `{"version": 1, "kind": "turn", "before_turn_no": <int>}`，非法 `422`）、`limit: int = 20`（`1 <= limit <= 50`）。
  - 全仓所有分页接口统一采用共享请求模型 `CursorPageQuery(cursor?, limit)` 与共享泛型响应基类 `CursorPageResponse[T] { items, next_cursor }`（以 `next_cursor != null` 表示是否有更多页，不冗余返回 `has_more`）。
  - 单事务查 `limit + 1` 条活跃 `Turn`（`turn_no DESC`）→ 计算 `next_cursor` → 反转为 `turn_no ASC` → 批量查 `user_messages`、`final_messages` 与 `active_turn_id`（严格 O(页大小)，不做全会话聚合）。
  - 响应 `TurnListResponse(CursorPageResponse[TurnResponse])`：`{ items: TurnResponse[], next_cursor: str | null, active_turn_id: EntityId | null }`。
- **`GET /api/v1/conversations/{conversation_id}/messages`**：
  - Query：`turn_id: list[EntityId]`（必填，1..50 个，重复去重，缺省/超限 `422`）。
  - 校验会话存在（`404`）后，批量查 `WHERE user_id = :u AND conversation_id = :c AND status = 'normal' AND turn_id = ANY(:turn_ids) ORDER BY sequence_no ASC`，返回 `TurnMessagesResponse { items: TurnStepMessageResponse[] }`（跨会话或已删 `turn_id` 不返回数据）。

### 8.5 SSE 事件协议与流式服务简化

- 路由：`GET /api/v1/conversations/{conversation_id}/turns/{turn_id}/events`（校验 `(user_id, conversation_id, turn_id)` 归属与 `normal`，缺失返回 `404`）。
- `ConversationStreamingService` 绑定固定 `turn_id`，移除 `latest.turn_id != target_turn_id` 跨轮切换分支，直接依据该 `Turn` 的 `turn_status` 判定冷启动等待（`running` + `0-0`）、终态 `[DONE]` 无停顿 25ms 排空及 `stream.reset`。
- **`AgentEventEnvelope`**：移除冗余 `request_message_id`，保留 `schema_version: 1`、`conversation_id`、`turn_id`、`type`、`created_at`、`data`。
- **`PublicMessage`**：与 `TurnStepMessageResponse` 对齐（`id`, `turn_id`, `sequence_no`, `role`, `content`, `tool_calls`, `tool_call_id`, `created_at`）。
- **`LoopCompletedData` & `LoopFailedData`**：补齐 `model_calls`、`tool_calls`、`first_token_at`、`finished_at`（成功路径取统一 UTC `finished_at` 同时写入事件与 `complete_turn`；失败路径取 `fail_and_repair` 返回的 `TurnRecord` 构造事件），使前端收到终态后**原地收敛当前 `Turn`，零全量重载**。

### 8.6 前端架构与交互

1. **删除文件**：删除 `frontend/src/stores/messages.ts` 与 `frontend/src/stores/snapshot.ts`。
2. **`useTurnStore`（单一内容真相源）**：
   - 维护每会话的 `items: TurnViewModel[]`（`TurnResponse` + `messages: TurnStepMessageResponse[]` + `messagesLoaded: boolean`，按 `turn_no ASC` 排序）、分页状态（`nextCursor`, `hasMore`, `loadingInitial`, `loadingOlder`, `loadingMessages`, `error`）与 `activeTurnId`。
   - `loadLatest(conversationId)`：先调 `GET /turns` 立即写入 store 渲染首屏；若 `items.length > 0`，紧接着发 **1 次** 批量 `GET /messages?turn_id=...` 按 `turn_id` 幂等合并回填步骤消息（防切会话过期覆盖，且与流式 `agent.message.persisted` 按 `message.id` 幂等合并）。
   - `loadOlder(conversationId)`：携带 `nextCursor` 拉取更早 20 轮前置拼接，再紧接 1 次批量 `GET /messages?turn_id=...` 补齐；前置插入前后保持 `scrollTop` 锚定防跳动。
   - `reloadTurn(conversationId, turnId)`：并行调用 `GET .../turns/{turn_id}` + `GET .../messages?turn_id={turn_id}` 原地刷新单轮（仅 `stream.reset` 兜底）。
3. **`useConversationStreamStore`**：
   - 按 `(conversationId, turnId)` 订阅，彻底去掉 `snapshots`、`requestMessageId` 和 `reload_messages`。
   - `submitTurn(conversationId: EntityId | null, content, clientMessageId)` 统一调 `POST /api/v1/conversations`；草稿页收到 `202` 后 `router.replace("/c/" + conversation.id)`，路由 watcher 跳过重复 `openConversation`。
   - `[DONE]` 与 `agent.loop.failed` 原地更新 `useTurnStore` 与 `useConversationStore`，**零 HTTP 重载**；刷新运行中会话时直接通过 `turn.events_url`（`after=0-0`）由 Redis Stream 重放恢复。
4. **UI 变更**：
   - 移除顶部会话累计 Token 展示（`[data-testid="conversation-token-usage"]`），仅保留每轮卡片底部的单轮实时/历史 Token 展示（`usage === null` 时隐藏）。
   - 失败错误内联展示在失败 `Turn` 卡片下方（语义化 `role="alert"` + 图标与文案）；顶部 `AppStatusBanner` 不再展示 `failed` 历史错误横幅。

### 8.7 F8 留给实施阶段（Builder）的细节与完成定义（DoD）

- **Builder 自主决策项**：Repository 内部 SQL 拆分与 Mapper 命名、前端轮次子组件拆分与滚动哨兵阈值、路由文件组织方式（合并 `messages.py` 或保留分组，遵循 `Router -> Service -> Repository`）、E2E 用例文件组织。
- **F8 完成定义**：
  1. `docs/contracts/phase1/` 与 `docs/specs/phase1/SPEC.md` 完成受控修订，OpenAPI 契约测试确认旧 `POST .../messages` 与会话级 `/events` 已移除。
  2. 新 Alembic 迁移在真实 PostgreSQL 上通过 `upgrade -> downgrade -> upgrade` 验证，全库 0 个物理外键。
  3. 真实 PostgreSQL + 真实 Redis 测试覆盖：`POST /conversations` 新建/续轮/幂等/`422` 互斥/`409` 冲突/`429` 配额/`503` 修复；`GET /turns` 倒序分页与 `active_turn_id`；`GET /turns/{turn_id}` 单轮查询；`GET /messages?turn_id=...` 批量与越权隔离；`GET /turns/{turn_id}/events` 独立轮次 SSE、终态元数据与 `stream.reset`。
  4. 前端单测覆盖：`useTurnStore` 倒序分页前置合并、紧接 `GET /turns` 的单次批量 `GET /messages` 补齐、终态零重载原地收敛、无 `sessionStorage` 依赖、内联轮次错误展示、无顶部会话累计 Token。
  5. Playwright E2E 覆盖：草稿页与续轮统一入口、超 1 页长对话首屏 + 折叠卡片点开无额外请求 + 向上翻页、终态零全量重载、内联错误、运行中刷新页面通过 `turns/{turn_id}/events?after=0-0` 恢复。
  6. 全仓 7 项门禁全绿（`ruff`、`mypy`、`pytest`、`typecheck`、`vitest`、`vite build` + `build-frontend.sh`、Playwright E2E）。
