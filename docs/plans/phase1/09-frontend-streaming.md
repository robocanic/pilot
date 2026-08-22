# Plan 09：前端 API、SSE Transport 与流式状态

## 状态与边界

- **状态**：Completed
- **依赖**：
  - Plan 01 与 Plan 02 已完成；前端技术选型、HTTP/SSE 公共契约和 golden fixtures 已通过 Review。
  - HTTP OpenAPI、SSE JSON Schema、事件顺序和共享 fixtures 已冻结。
  - 前端基础 TypeScript/Vue 工程可以安装依赖。
  - 后端不要求已经可运行；本 Plan 通过 Fake HTTP Client 和 Fake EventSource 独立验证。
- **可并行项**：
  - 可与 Redis/SSE 后端、Agent 和 Provider 实现并行。
  - Plan 10 在本 Plan targeted tests 通过并完成 Store/Fake Store 交接后启动；不得与本 Plan 同时修改前端公共状态或依赖文件。
- **独占路径**：
  - `frontend/src/api/**`
  - `frontend/src/stores/**`
  - `frontend/src/composables/**`
  - `frontend/src/types/**`
  - `frontend/tests/streaming/**`
  - `frontend/vitest.config.*`
  - 首次建立前端依赖时，可独占 `frontend/package.json`、根 `pnpm-lock.yaml` 和前端 TypeScript 测试配置；一次性加入 Phase 1 已确认的 UI 与 Playwright 依赖，后续 Plan 不应并行改锁文件。
- **只读路径**：
  - `docs/contracts/phase1/**`
  - 后端 Pydantic Schema 与生成的 OpenAPI。

## 目标

建立与 UI 组件库无关的前端数据和传输层：

- 普通 HTTP 管理 Session、Conversation、Message。
- GET SSE 管理当前 Conversation 的流式事件。
- 按 Completion ID 聚合多个临时 assistant Message。
- 按 Tool Call `index` 聚合分片参数。
- 按 Redis SSE ID 去重。
- 刷新页面后从 sessionStorage 恢复本轮临时状态，并从最后游标之后续接。
- `agent.message.persisted` 到达后，将临时展示与正式 Message 合并。
- `agent.stream.reset` 后回到 PostgreSQL HTTP 事实来源。

本 Plan 不渲染页面，不直接依赖 Element-Plus-X 请求 Hook。

## 输入与冻结契约

### HTTP

- 所有 API 位于 `/api/v1`。
- 实体 ID 在 JSON 和 URL 中均为十进制字符串，前端统一为 `type EntityId = string`。
- 必须使用冻结 OpenAPI 中的：
  - `GET /bootstrap`
  - Conversation 列表、创建、详情、改名、软删除
  - Message 列表
  - `POST /conversations/{id}/messages`
- 发送消息成功返回 `202`、`conversation.agent_status=running`、正式 `user_message` 和 `events_url`。
- `client_message_id` 使用前端生成的 UUID，只用于发送幂等，不是实体 ID。
- PostgreSQL Message 是刷新后的事实来源；SSE delta 不是 Message API 资源。

### SSE

- 默认 `message` 事件的 `data` 是标准 `chat.completion.chunk`，或终止标记 `[DONE]`。
- JSON chunk 内的 `id` 是 Completion ID；`event.lastEventId` 是 Redis Cursor，必须分别保存。
- Agent 事件使用 `event: agent.*` 和 `schema_version=1` 信封。
- `finish_reason=tool_calls` 只结束当前模型调用，不结束 Agent Loop。
- 只有 `agent.loop.completed` 加随后唯一 `[DONE]` 表示成功完成。
- `agent.message.persisted` 用冻结字段关联 Completion ID 或 Tool Call ID，并携带正式 Message。
- `agent.tool.started/completed/failed` 只更新 Tool 展示状态。
- `agent.stream.reset` 要求关闭流、丢弃不可信临时态、重新通过 HTTP 同步。
- 每处理一个有效业务事件后，原子更新当前内存状态与 sessionStorage 快照。
- sessionStorage Key 至少包含 `user_id + conversation_id`；快照必须包含：
  - `schema_version`
  - `request_message_id`
  - `last_event_id`
  - `seen_event_ids`
  - `streaming_messages`
  - Tool 展示状态
  - 当前 Loop 终态/错误
- 新 user Message 开始前清理旧快照；Loop 完成并同步正式消息后清理本轮快照。
- 无有效快照时，从 `after=0-0` 回放当前 Stream。
- 共享 fixtures 是测试唯一事件样本来源，不得在前端另造语义不同的 fixtures。

如果 OpenAPI 和 fixtures 对同一字段定义不一致，停止并交给契约负责人处理；不得用 `any` 或宽松解析掩盖冲突。

## 明确交付物

1. 类型安全 HTTP Client 和统一错误映射。
2. 从冻结 OpenAPI 生成或校验 TypeScript API 类型；禁止手写一套不同名称的数据模型。
3. 可注入的 `EventStreamClient` / `EventSourceFactory`：
   - 生产实现使用浏览器 EventSource。
   - 测试实现使用 Fake EventSource。
   - 页面刷新时通过 `?after=<saved cursor>` 建立新连接。
4. Pinia Stores：
   - `sessionStore`
   - `conversationStore`
   - `messageStore`
   - `conversationStreamStore`
5. 纯 reducer 或等价的可测试状态转换层。
6. 带版本的 sessionStorage snapshot codec，解析失败时安全丢弃并重新同步。
7. 共享 fixture replay helper，支持：
   - 单步派发
   - 指定 checkpoint 断开
   - 重放重复事件
   - 触发 error/reconnect/reset
8. Vitest 自动化测试。

## 实施步骤

1. **建立类型边界**
   - 定义 `EntityId = string`。
   - 从 OpenAPI 生成/导入 API 类型。
   - 对 SSE envelope 和 snapshot 做运行时校验；不要信任任意 JSON。
2. **实现 HTTP Client**
   - 统一 base path、JSON 解析、错误信封和取消。
   - API 层只返回类型校验后的数据，不直接修改 UI。
3. **实现可注入 EventStreamClient**
   - 浏览器实现只负责连接和转成内部 `IncomingSseEvent`。
   - reducer 不直接依赖全局 `EventSource`。
   - heartbeat comment 不应进入 reducer。
4. **实现纯 reducer**
   - 先按 `lastEventId` 去重，再处理 payload。
   - Completion ID 分组，文本 delta 依序拼接。
   - `delta.tool_calls[]` 按 `index` 聚合 `id/name/arguments`。
   - 多个模型调用产生多个 streaming assistant，不得覆盖。
   - `[DONE]` 在 JSON parse 之前分支处理。
5. **实现持久化消息合并**
   - `agent.message.persisted` 只用冻结关联字段匹配临时项。
   - 正式 Message 替换或合并临时展示，不创建重复项。
6. **实现 Store 编排**
   - 发送成功后立即放入正式 user Message，重置游标至 `0-0`，连接 `events_url`。
   - 切换 Conversation 时关闭旧连接。
   - running Conversation 恢复快照后再连接。
   - reset、completed、failed 的输入框可用性和同步时机必须明确。
7. **实现 snapshot**
   - Key 包含 user 与 Conversation。
   - 快照版本、request Message 不匹配时丢弃。
   - 每次有效事件处理后同步写入，不允许只保存 Cursor 而丢失对应聚合状态。
8. **用共享 fixtures 完成测试**
   - 不连接真实后端。
   - 覆盖 happy path、重复、断开续接、Tool 失败继续、Loop 失败和 reset。
9. **冻结 Store 公共接口**
   - 向 Plan 10 提供 state/getters/actions 列表和 Fake Store 示例。

## 禁止越界

- 不实现页面、组件、Router、Markdown 或 Element-Plus-X 适配。
- 不修改后端。
- 不把 SSE 临时 assistant 写入 HTTP Message Store 伪装成正式 Message。
- 不把 `finish_reason=tool_calls` 当成 Loop 完成。
- 不用 Completion ID 代替 Redis Cursor，也不用 Cursor 代替 Completion ID。
- 不使用组件库自带的请求 Hook 作为业务协议。
- 不把 `provider_state`、Provider 私有 reasoning 字段或上游原始对象放进 Store。
- 不用固定定时器模拟可靠重连；测试必须显式驱动 Fake EventSource。
- 不修改共享 fixtures 来适配 reducer。
- 不在本 Plan 中做 Docker、FastAPI SPA fallback 或 Playwright E2E。

## 自动化验证

### Targeted

```powershell
pnpm --dir frontend test:unit -- tests/streaming
pnpm --dir frontend typecheck
```

必须覆盖：

- HTTP 响应模型和 SSE envelope 的运行时校验。
- Entity ID 全程保持字符串。
- 多 Completion ID 的文本聚合。
- Tool Call 名称和 arguments 分片按 `index` 聚合。
- `finish_reason=tool_calls` 不结束 Loop。
- `message.persisted` 临时转正式。
- Tool started/completed/failed 状态。
- 重复 SSE ID 不产生重复文本、Message 或 Tool 卡片。
- 快照恢复后请求 `?after=<last_event_id>`。
- 无快照时从 `0-0` 回放。
- snapshot 版本或 request Message 不匹配时重新同步。
- reset 后关闭流并 HTTP 重载。
- Loop 完成和 `[DONE]` 后同步并清理快照。
- Store 不出现 `provider_state`。

### Full regression

```powershell
pnpm --dir frontend test
pnpm --dir frontend typecheck
pnpm --dir frontend build
```

后端尚未完成不构成本 Plan targeted tests 的阻塞；所有传输和 reducer 测试必须仅凭共享 fixtures 通过。

## 验收清单

- [x] HTTP、SSE 和 snapshot 均有窄而明确的类型边界。
- [x] 所有 SSE reducer 测试使用共享 fixtures 与 Fake EventSource。
- [x] 多轮模型调用、Tool Call 分片和 Tool 状态正确聚合。
- [x] 事件按 Redis ID 去重，至少一次交付不造成重复展示。
- [x] 页面刷新所需快照包含游标及其对应完整临时状态。
- [x] reset、completed、failed 的状态转换可重复、幂等。
- [x] Store 与 Element-Plus-X、DOM 组件完全解耦。
- [x] `provider_state` 未进入 API 类型、Store、snapshot 或日志。
- [x] 未修改独占路径之外的业务文件。

## 交接说明

交接给 UI 和 E2E Plan 时必须提供：

- Store 公共 state/getters/actions 表。
- `EventStreamClient` 生产与 Fake 实现的创建方式。
- 如何载入共享 fixture 并停在指定 checkpoint。
- sessionStorage Key 与 snapshot Schema。
- Targeted/full regression 的命令和结果。
- 已覆盖 fixture 矩阵。
- 尚需最终接线的 Vite proxy、真实 API base URL 和应用入口事项。
- 任何上游契约问题单独列出，不在前端以兼容分支长期保留。

## 实施结果与交接

> 完成日期：2026-07-26
> Node：24.14.0
> pnpm：11.11.0
> 结果：P09 targeted、全量测试、严格类型检查和生产构建均通过

### 工程与依赖

- 建立唯一前端 workspace：根 `pnpm-workspace.yaml`、根 `pnpm-lock.yaml` 和
  `frontend/package.json`。
- 生产依赖锁定为 Vue 3.5.40、Pinia 4.0.2、Vue Router 5.2.0、Element Plus
  2.14.3、vue-element-plus-x 2.0.3、markdown-it 14.3.0、DOMPurify 3.4.12。
- 开发依赖锁定为 Vite 8.1.5、Vitest 4.1.10、TypeScript 5.9.3、vue-tsc 3.3.8、
  `@vitejs/plugin-vue` 6.0.8、`@playwright/test` 1.62.0、`@types/node` 26.1.1。
- TypeScript 应用、测试和 Node 配置均启用 `strict` 与
  `noUncheckedIndexedAccess`；外部 HTTP/SSE/snapshot 数据全部先作为 `unknown`
  再经运行时 parser 收窄。
- `.pnpm-store/` 已加入根 `.gitignore`，本地依赖缓存不进入版本控制。
- `frontend/src/main.ts` 只提供可构建的 Pinia/Vue 空入口；P09 未实现页面、Router、
  组件、Markdown 或 Element-Plus-X wrapper。

### Transport 与 snapshot 接口

- HTTP：`ApiClient` 通过显式 `BaseHttpTransport` 注入；生产使用
  `BrowserHttpTransport`。所有 URL 固定在 `/api/v1`，统一解析成功响应模型与
  `ErrorEnvelope`，`POST messages` 严格要求 `202`。
- SSE：`EventStreamClient` 通过 `BaseEventSourceFactory` /
  `BaseEventSourceConnection` 注入；生产使用 `BrowserEventSourceFactory`，
  测试使用 `FakeEventSourceFactory`。连接形式为
  `/api/v1/conversations/{id}/events?after=<redis-stream-id>`。
- Redis Stream ID 与 Completion ID 使用不同的 branded 类型；Entity ID 保持十进制
  `string`。
- Snapshot：`StreamSnapshotRepository` 通过 `BaseSnapshotStorage` 注入；生产使用
  `SessionSnapshotStorage`。Key 为
  `pilot:stream:v1:{user_id}:{conversation_id}`。
- Snapshot schema_version 为 1，包含 `conversation_id`、`request_message_id`、
  `last_event_id`、`seen_event_ids`、全部 `streaming_messages`、Tool 展示状态、
  `phase`、`error`、`loop_completed` 和 `received_done`。版本、结构或 request
  Message 不匹配时删除；reset 和成功 `[DONE]` 清理后，同一事件处理不会再次保存。

### Store 公共接口

| Store | State / getters | Actions |
| --- | --- | --- |
| `sessionStore` | `user`、`config`、`loading`、`error`；`isReady` | `load`、`clear` |
| `conversationStore` | `items`、`current`、`nextCursor`、`loading`、`error`；`currentId`、`inputEnabled` | `loadInitial`、`loadMore`、`create`、`select`、`rename`、`remove`、`upsert`、`setAgentStatus` |
| `messageStore` | `byConversation`、加载/错误状态；`forConversation`、`latestUserMessageId` | `loadAll`、`acceptUserMessage`、`acceptPersistedMessage`、`upsert`、`clear` |
| `conversationStreamStore` | `stream`、`connectionState`、`transportError`；`isRunning`、`inputEnabled` | `submitMessage`、`start`、`resume`、`open`、`consume`、`stop` |

P10 优先通过 `useConversationStreaming()` 使用 `messages`、`inputEnabled`、`send`、
`selectConversation` 和 `disconnect`，不直接接触 EventSource。测试目录中的
`createFakeStoreHarness()` 展示了如何创建隔离 Pinia 和四个 Store；Fake
EventSource、HTTP transport、snapshot storage 也全部只位于测试目录。

### Reducer 与 fixture 覆盖

- 共享样本只从 `docs/contracts/phase1/http-golden.json` 和
  `docs/contracts/phase1/sse-golden.json` 读取；测试变体从已校验的共享 envelope/chunk
  派生，不维护第二套 JSON fixture。
- 覆盖 HTTP 响应模型/error、未知私有字段拒绝、Entity ID 字符串边界、多个 Completion ID、
  Tool name/arguments 分片、`finish_reason=tool_calls`、assistant/tool persisted 合并、
  Tool started/completed/failed、Redis ID 去重、snapshot 恢复/失效、Fake EventSource
  单步/checkpoint/重复/error、`loop.failed`、reset、`loop.completed → [DONE]`。
- `agent.loop.completed` 只标记 `completing`；随后 `[DONE]` 才执行一次 HTTP Message
  重载、关闭连接和清理 snapshot，避免重复同步。
- reset 和损坏事件会关闭流、清空不可信临时态、删除 snapshot 并通过 HTTP 重载；
  网络 error 交给原生 EventSource 重连，不使用固定 timer。

### 实际验证

```text
pnpm --dir frontend test:unit -- tests/streaming
# 5 test files passed; 19 tests passed

pnpm --dir frontend typecheck
# vue-tsc app + tsc tests + tsc node configs passed

pnpm --dir frontend test
# 5 test files passed; 19 tests passed

pnpm --dir frontend build
# Vite production build passed; 17 modules transformed
```

### 修改文件

- 根配置：`.gitignore`、`pnpm-workspace.yaml`、`pnpm-lock.yaml`。
- 前端工程：`frontend/package.json`、`frontend/index.html`、`frontend/vite.config.ts`、
  `frontend/vitest.config.ts`、`frontend/tsconfig*.json`、`frontend/src/main.ts`。
- 数据与传输：`frontend/src/types/**`、`frontend/src/api/**`。
- 状态与编排：`frontend/src/stores/**`、`frontend/src/composables/**`。
- 测试：`frontend/tests/streaming/**`。
- 本交接：`docs/plans/phase1/09-frontend-streaming.md`。

未修改后端或 `docs/contracts/phase1/**`。Vite `/api` 开发代理、真实应用 Router/UI、
Element-Plus-X wrapper、Markdown 渲染和 Playwright E2E 仍按 P10/P12 接线；当前无上游
契约 blocker。

## Tool Call 空 ID 聚合修复交接（2026-08-16）

- 部分 OpenAI-compatible Provider 只在首个 `delta.tool_calls[index]` 分片返回真实 ID，后续分片返回 `id: ""`。
- reducer 现将空 ID 视为“本分片未提供 ID”，按相同 index 保留此前获得的真实 `tool_call_id`；名称和参数仍继续聚合。
- Tool 展示状态继续由 `agent.tool.started/completed/failed` 驱动，并与 chunk 聚合结果按真实 ID 合并为一张卡片。
- reducer 同时清理并拒绝创建空 `toolCallId` 的临时 ToolDisplay，避免历史无效状态进入展示层。
- 回归测试覆盖“首片真实 ID、续片空 ID、随后 started”序列；旧实现稳定产生真实 ID 与空 ID 两个 Tool 状态，修复后只保留一个 `started` 状态。

实际验证：

```text
pnpm --dir frontend test
18 test files passed; 69 tests passed

pnpm --dir frontend typecheck
vue-tsc app + tsc tests + tsc node configs passed

pnpm --dir frontend build
Vite production build passed; 1748 modules transformed
```
