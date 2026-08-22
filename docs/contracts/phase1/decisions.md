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
  轨迹收敛为一个 Pilot 回复组。这只是派生视图模型，不新增 Run 资源，不修改 HTTP/SSE
  wire format。运行中的临时项使用 Stream State 已校验的 `requestMessageId` 加入同一组。
- 锁定的 `vue-element-plus-x@2.0.3` 已移除 v1 内置 Typewriter；Phase 1 按 Element-Plus-X v2
  官方迁移方案，在 `Bubble` 内使用独立 `x-markdown-vue` 的 `MarkdownRenderer` 与
  `enable-animate`。该适配只存在于 UI wrapper，不接管应用的 SSE 请求、聚合或快照。
- 2026-08-17 受控修订配置层级：根节点收敛为 `application`、`database`、`redis`、`auth`、
  `logging`、`llm`、`agent`、`events`。Tool executor 默认值和具体 Tool 统一位于
  `agent.tools`；SSE heartbeat 与 Redis Stream retention 分别位于 `events.sse` 和
  `events.redis_stream`。本次不保留旧 YAML key 或旧环境变量别名，未知旧 key 继续启动失败。
