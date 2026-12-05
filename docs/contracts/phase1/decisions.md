# Phase 1 P02 契约裁决

- Completion ID 由 Runner 拥有，每次模型调用首个 `messages` chunk 到达时通过
  `BaseCompletionIdFactory` 创建。锁定版本的 `messages` 流元数据包含
  `langgraph_node=model`；模型原始 chunk 可以保留自己的 ID，但 LangChain 会追加
  `chunk_position=last` 的终止 chunk，该 chunk ID 与随后 `after_model` 中完整 `AIMessage.id`
  一致。Runner 以当前 model-node 调用窗口聚合，并在终止 chunk 上记录
  `AIMessage.id -> Completion ID` 关联；公开 Completion ID 不采用 Provider ID 或数据库
  Message ID。
- EventSink 写入失败进入单向 degraded 状态：首次失败后不再尝试写本轮事件，不取消 Agent，
  PostgreSQL 完整 Message 和终态仍正常提交；Conversation 不因仅有流降级而写入
  `last_error_*`。客户端连接或重连时由 SSE 根据缺失 Stream 返回
  `agent.stream.reset`，再从 HTTP/PostgreSQL 同步。
- 相同 `client_message_id` 的幂等请求返回 `202` 和原 user Message；不得清理 Stream、创建
  Message 或启动第二个 Task。
- `[DONE]` 是成功路径中独立的 Redis Stream 记录，拥有独立 SSE ID，严格跟在
  `agent.loop.completed` 后且整轮只出现一次。失败路径在 `agent.loop.failed` 后关闭，
  不发送 `[DONE]`。
- `agent.stream.reset.reason` 固定为 `cursor_expired`、`stream_missing`、
  `terminal_stream_missing`、`corrupt_event`。
- HTTP 列表默认每页 20 条、最多 100 条；cursor 是服务端生成的 opaque URL-safe token，
  最后一页 `next_cursor=null`。公开实体 ID 均为十进制字符串。
- `agent.message.persisted.data.message_kind` 是 assistant/tool 的唯一显式判别字段；
  assistant 必须只有 `completion_id`，tool 必须只有 `tool_call_id`。
- `create_agent.astream(..., stream_mode=["messages", "updates", "custom"], version="v2")`
  是锁定版本可用的多流 API；迭代项为
  `{"type": <mode>, "ns": <namespace>, "data": <payload>}`，不是旧版
  `(mode, payload)` tuple。`astream_events(version="v2")` 不是 Runner 的主数据源。
- 锁定版本的默认 ToolNode 并发调度同一 assistant Message 中的多个 Tool Call。Phase 1
  在 `awrap_tool_call` 外层保留应用协调器，但从全链路串行修订为“Tool Handler 并行、结果按
  `tool_calls[]` index 有序提交”。协调器不依赖默认任务完成顺序或 Provider 参数；它必须在并发前
  校验完整批次，并保证 tool Message、`message.persisted` 与 terminal Tool 事件的稳定 index 顺序。
- 前端以已有 `request_message_id` 作为 Agent Loop 展示分组键，将本轮 assistant/tool
  轨迹收敛为一个 麦芽（Mera） 回复组。这只是派生视图模型，不新增 Run 资源，不修改 HTTP/SSE
  wire format。运行中的临时项使用 Stream State 已校验的 `requestMessageId` 加入同一组。
- 锁定的 `vue-element-plus-x@2.0.3` 已移除 v1 内置 Typewriter；Phase 1 按 Element-Plus-X v2
  官方迁移方案，在 `Bubble` 内使用独立 `x-markdown-vue` 的 `MarkdownRenderer` 与
  `enable-animate`。该适配只存在于 UI wrapper，不接管应用的 SSE 请求、聚合或快照。
- 2026-08-17 受控修订配置层级：根节点收敛为 `application`、`database`、`redis`、`auth`、
  `logging`、`llm`、`agent`、`events`。Tool executor 默认值和具体 Tool 统一位于
  `agent.tools`；SSE heartbeat 与 Redis Stream retention 分别位于 `events.sse` 和
  `events.redis_stream`。本次不保留旧 YAML key 或旧环境变量别名，未知旧 key 继续启动失败。
- 2026-12-05 受控修订（`fix-phase1`）：
  1. **`Turn` 模型、全库无物理外键与生效主线上下文**：正式引入 `Turn`（`turns` 表）作为单次 Agent Loop
     执行的权威事实记录与分析主表（`turn_status` 为 `running` / `completed` / `failed`）；
     `Conversation.agent_status` 与 `last_error_*` 作为最新摘要在同一终态事务中同步维护。全库统一
     拆除存量 4 个物理外键（`fk_conversations_user_id_users`、`fk_messages_user_id_users`、
     `fk_messages_conversation_id_conversations`、`fk_messages_request_message_id_messages`），
     严禁使用物理外键；`messages` 新增逻辑列 `turn_id`（`user` 为 `NULL`，`assistant`/`tool`
     非空），`uq_messages_conversation_tool_call` 替换为按 Turn 隔离的
     `uq_messages_turn_tool_call`（`UNIQUE (turn_id, tool_call_id) WHERE role = 'tool' AND tool_call_id IS NOT NULL`）。
     `load_context` 仅加载 `sequence_no <= request_message.sequence_no` 且所属 `Turn` 为
     `status = 'normal' AND is_active = TRUE` 的生效主线消息，并从末尾有界窗口回溯至完整 tool-call 分组边界。
  2. **Redis Stream 按 `turn_id` 隔离与冷启动等待**：Redis Stream Key 变更为
     `conversation:{conversation_id}:turn:{turn_id}:events`，依赖 TTL 自然过期，彻底移除跨轮
     `clear()`。SSE 入口当 `agent_status=running`、`cursor == 0-0` 且该 `turn_id` 流尚无事件时，
     进入冷启动 `XREAD BLOCK` 等待，不立即返回 `agent.stream.reset(stream_missing)`；心跳轮询复核
     `Turn` 状态，仅在已入终态且流缺失或超过冷启动阈值时重置。前端收到 `agent.stream.reset` 或
     `corrupt_event` 后，除重载消息外必须同步刷新当前 Conversation 详情以更新真实 `agent_status`。
  3. **F2 终态收口与 Middleware 顺序**：`create_agent` 对 `aafter_model` 采用逆序执行，编排确保
     `LimitMiddleware.aafter_model` 先于 `MessagePersistenceMiddleware.aafter_model` 执行。graph
     正常退出后的终态收口顺序固定为：先向 Redis 写入 `agent.loop.completed`（附带 `final_message_id`
     与累计 `usage`）和 `[DONE]` → 释放 `TaskRegistry` 的活跃 `conversation_id` 槽位（同时在 draining
     集合保留强引用直到协程退出）→ 在同一事务中提交 `complete_turn`（`Turn=completed` +
     `Conversation=idle`）。
  4. **F3 `invalid_tool_calls` 方案 A**：`AIMessage.invalid_tool_calls` 中具备合法 `id` 与 `name`
     的条目，并入本轮 `assistant` 消息的 `tool_calls` 持久化，并由 `ToolExecutionMiddleware` /
     `ToolExecutor` 直接产出 `tool_invalid_arguments` `ToolMessage` 与 `agent.tool.failed` 回传模型
     自愈；仅当条目缺失 `id` 或 `name` 时立即抛出 `agent_invalid_tool_call` 经 `fail_and_repair` 终止。
  5. **`stream_usage` 与实时/历史 Token 用量**：`ProviderProfileCapabilities` 新增
     `supports_stream_usage: bool`（`openai`/`deepseek`/`qwen` 默认 `True`，`custom` 默认 `False`）；
     `llm.stream_usage: bool | None = None` 为可选覆写（`None` 时跟随 Profile 默认值）。流尾仅含
     `usage` 的 chunk 安全忽略不报错。`AgentEventEnvelope` 新增顶层 `turn_id`（`^[1-9][0-9]*$`），
     `agent.message.persisted`（`assistant` 可选带 `usage`，`tool` 必须为 `null`）、
     `agent.loop.completed` 与 `agent.loop.failed` 附带当前 Turn 累计 `usage`（非负整数，缺失为 `null`）。
     新增只读接口 `GET /api/v1/conversations/{conversation_id}/turns` 返回 `TurnListResponse`
     （`items` 与 `total_usage`），`POST /api/v1/conversations/{id}/messages` 同步返回 `turn`。
- 2026-12-05 受控修订（`fix-phase1` v2.0 F8 — Turn-First 对话协议与前端重构，替代 v1.0 过渡性接口）：
  1. **统一发起对话入口并取消空会话**：`POST /api/v1/conversations`（`202 Accepted`）接收
     `ConversationSubmitRequest(conversation_id?, content, client_message_id, title?)`，返回
     `TurnSubmissionResponse { conversation, turn }`。`conversation_id=null` 时原子创建会话 + 首轮
     `Turn` 并启动 Loop；传入 `conversation_id` 时向已有会话追加新轮（同时传入非空 `conversation_id`
     与非空 `title` 返回 `422`）。移除旧 `POST /api/v1/conversations/{id}/messages`。`messages` 幂等唯一索引
     由 `(user_id, conversation_id, client_message_id)` 收紧为用户级 `uq_messages_user_client_message
     (user_id, client_message_id)`，跨会话或已删会话复用返回 `409 client_message_id_conflict`。
  2. **统一游标分页契约 + 轮次倒序分页 + 单次批量拉步骤消息**：全仓所有游标分页接口统一采用共享请求参数
     `CursorPageQuery(cursor?, limit)` 与共享响应基类 `CursorPageResponse[T] { items, next_cursor }`
     （`next_cursor !== null` 即等价表示还有更多页，不冗余下发 `has_more`）。`GET /api/v1/conversations/{id}/turns`
     支持不透明校验游标 `cursor`（`before_turn_no`）与 `limit`（默认 20、上限 50），每页返回按 `turn_no ASC`
     排列的 `TurnResponse`（含 `events_url`、`user_message`、`final_message`，不含大体积中间步骤）、
     `next_cursor` 与 `active_turn_id`，并**移除会话级 `total_usage`**。新增单轮查询
     `GET /api/v1/conversations/{id}/turns/{turn_id}`；`GET /api/v1/conversations/{id}/messages`
     改造为必填 `turn_id` 列表（1..50 个）批量查询这些轮次的 `assistant`/`tool` 步骤消息。
     `ConversationResponse` 移除 `events_url`，新增 `active_turn_id`（`conversations` 表结构不变）。
  3. **固定 `turn_id` SSE 与零全量重载收口**：SSE 路由升级为
     `GET /api/v1/conversations/{id}/turns/{turn_id}/events`，移除会话级 `GET /conversations/{id}/events`
     与跨轮切换分支。`AgentEventEnvelope` 移除冗余 `request_message_id`；`PublicMessage` 对齐
     `TurnStepMessageResponse`（含 `turn_id` 与 `created_at`，移除 `conversation_id`、`request_message_id`）；
     `LoopCompletedData` 与 `LoopFailedData` 补齐 `model_calls`、`tool_calls`、`first_token_at`、
     `finished_at`（成功路径与 `complete_turn` 共用同一 UTC `finished_at`），前端收到 `[DONE]` /
     `agent.loop.failed` 原地收敛当前 `Turn`（零 HTTP 重载），删除 `useMessageStore` 与 `sessionStorage` 快照。
- 2026-12-05 受控修订（`fix-phase1` v4.0 F10 — 后端并发、协程、数据结构与多 Worker 租约加固）：
  1. **多 Worker Turn 租约与安全恢复**：`turns` 表新增 `lease_owner VARCHAR(128) NULL` 与
     `lease_expires_at TIMESTAMPTZ NULL` 及部分索引 `ix_turns_running_lease_expires`。实例创建运行中
     `Turn` 时写入本实例 `worker_id` 与初始租约过期时间；`AgentRunner` 运行期间通过受托管后台心跳协程
     按 `agent.loop.lease_heartbeat_interval_seconds` 续约（续约失败说明租约已被回收，立即中止本轮）。
     `LoopRecoveryService` 默认仅回收租约已过期或无租约的 `running` Turn（分批扫描且隔离单条异常），
     并在孤儿会话修复与 `soft_delete_with_messages` 中显式确认无运行中 Turn，支持多 Worker 与零停机滚动发布。
  2. **SSE 终态回放完整性、TTL 续期与鉴权节流**：SSE 观察到 `Turn` 进入非 `RUNNING` 终态时，先非阻塞
     排空 `current` 之后全部剩余 Redis 条目再校验终态（失败路径带短暂有界排空窗口避免先落库后写事件误报
     `terminal_stream_missing`）；`AgentRunner` 已写出 `agent.loop.completed` + `[DONE]` 后若
     `complete_turn` 异常不再追加 `agent.loop.failed`；心跳复用原子 `EXPIRE` 续期活跃流并节流被动会话校验；
     阻塞 `XREAD` 使用独立有界 Redis 连接池并设置全链路超时。
  3. **多语句只读快照与资源/安全边界**：多语句只读查询使用 `REPEATABLE READ READ ONLY`；HTTP 不安全方法
     先校验请求头再有界分块读取请求体；`web_fetch` 固定已校验公网 IP 建连、预构建 `SSLContext`、禁用压缩
     解压放大；数据库与 Redis 客户端统一配置连接池上限与超时。
