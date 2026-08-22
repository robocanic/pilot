# Plan 05：Redis Streams 与可续接 SSE

## 状态与边界

- **状态**：Completed
- **依赖**：
  - Plan 01 与 Plan 02 已完成，Redis 配置、`BaseAgentEventSink`、公开 SSE Schema 和 golden fixtures 已冻结。
  - 基础后端工程、异步 Redis 客户端和测试配置已经可用。
  - P02 已冻结 `BaseConversationStreamAccess`；本 Plan 使用 Fake 实现按 `conversation_id + user_id` 校验归属并读取 `agent_status`，不等待 P03/P04。
  - `OpenAIChatCompletionChunk`、`AgentEventEnvelope` 及共享 SSE fixtures 已由契约负责人冻结。
- **可并行项**：
  - 可与 Agent、Provider、Tool 执行实现并行；本 Plan 使用 Fake Event Producer，不等待真实 Agent。
  - 可与 Plan 09、Plan 10 并行；双方只共享只读契约和 fixtures。
- **独占路径**：
  - `backend/app/services/__init__.py`
  - `backend/app/services/streaming.py`
  - `backend/app/api/v1/__init__.py`
  - `backend/app/api/v1/events.py`
  - `backend/tests/unit/test_streaming*.py`
  - `backend/tests/integration/test_sse*.py`
  - 若需测试支持，仅限 `backend/tests/support/streaming/**`
- **共享路径规则**：不得直接修改 `schemas/sse.py`、Conversation Repository、Agent Runner、应用总路由或配置总表。缺少依赖注入或路由注册时，在交接中列出，由最终接线 Plan 处理。

## 目标

实现 Conversation 维度的临时 Redis Stream 和 GET SSE 订阅端点，使 Agent 协程与浏览器连接解耦，并满足：

- 浏览器断开不会取消事件生产者。
- 页面刷新或网络重连后可以从最后 Redis Stream ID 之后续读。
- 同一事件允许至少一次交付，客户端可以按事件 ID 实现等效一次展示。
- 后端重启不恢复 Agent Loop；Redis 不是 PostgreSQL Message 的事实来源。

本 Plan 不运行 LangChain Agent。测试通过 Fake Event Producer 按共享 golden fixture 写入事件。

## 输入与冻结契约

以下内容视为冻结输入，不得在本 Plan 中自行改名或扩展：

- Redis Key：`conversation:{conversation_id}:events`。
- Redis Stream ID 直接作为 SSE `id`；必须按 `<milliseconds>-<sequence>` 两段整数比较，禁止字符串字典序比较。
- Redis Entry 至少包含：
  - `event`：空字符串表示 EventSource 默认 `message`；否则为 `agent.*`。
  - `data`：已经通过冻结 Schema 校验的 UTF-8 JSON，或终止标记 `[DONE]`。
- 默认 `message` 的 JSON `data` 是标准 `chat.completion.chunk`；JSON 内 `id` 是 Completion ID，与 SSE `id` 无关。
- Agent 事件使用 `event: agent.*` 和 `AgentEventEnvelope(schema_version=1, ...)`。
- 支持事件：
  - `agent.loop.started`
  - `agent.message.persisted`
  - `agent.tool.started`
  - `agent.tool.completed`
  - `agent.tool.failed`
  - `agent.loop.completed`
  - `agent.loop.failed`
  - `agent.stream.reset`
- 一个成功 Agent Loop 只产生一次 `data: [DONE]`；中间 `finish_reason=tool_calls` 不产生 `[DONE]`。
- 游标来源为查询参数 `after` 和请求头 `Last-Event-ID`：
  - 两者均合法时选择更新者。
  - 只有一个合法值时使用该值。
  - 均无合法值时使用 `0-0`。
  - 续读是排他的，不得重新返回等于游标的记录。
- 每次新 Agent Loop 开始前由上游 Runner 清理旧 Stream；本服务只提供清理能力，不自行判断何时开始新 Loop。
- 每次 `XADD` 后刷新 TTL，并使用近似 `MAXLEN`。
- XREAD 阻塞时间必须短于 heartbeat 周期；空闲输出 `: ping` comment。
- 在读取 Redis 前必须先完成用户归属校验。
- Conversation 已不为 `running` 且事件已消费完时正常关闭。
- 游标早于最早可用事件、运行期间 Stream 丢失，或终态 Conversation 的 Stream 不存在时，发送一次 `agent.stream.reset` 后关闭。
- 共享 fixtures 位于契约 Plan 指定的 `docs/contracts/phase1/` 下。本 Plan 只能读取，不能复制出另一套或改写。

如果上述任一 Schema 或 fixture 缺失、相互冲突，停止实现对应部分并向契约负责人提交阻塞项；不得创造第二套临时协议。

## 明确交付物

1. `RedisAgentEventSink`，实现 P02 冻结的 `BaseAgentEventSink.append`，并且是生产代码中唯一执行 Redis `XADD` 的 Adapter。
2. `ConversationEventStore` 或等价的 SSE 读取/维护窄接口：
   - `read_after`
   - `clear`
   - `refresh_ttl`
   - `first_id` / 判断游标是否已被裁剪所需的最小查询
3. Redis 实现：
   - 单次 `XADD`。
   - 近似 `MAXLEN`。
   - 每次 append 后刷新 TTL。
   - 阻塞 `XREAD` 和连接取消处理。
4. Redis Stream ID 值对象或集中式解析/比较函数。
5. SSE wire serializer：
   - 默认 message 不写 `event:`。
   - Agent event 显式写 `event:`。
   - 每条数据正确写 `id:`、`data:` 和空行。
   - heartbeat 不携带业务事件 ID。
6. `GET /api/v1/conversations/{id}/events` 的独立 APIRouter，可供应用总路由接入。
7. Fake Event Producer，能够把共享 `.sse` fixture 转换为 Redis entries，或使用同源结构化 fixture 逐条写入。
8. 单元测试和使用真实 Redis 的集成测试。

## 实施步骤

1. **核对契约**
   - 找到唯一的 SSE Pydantic Schema 和共享 fixtures。
   - 用 Schema 解析所有 JSON fixture，确认没有 `provider_state`、密钥、DSN 或堆栈。
2. **实现游标**
   - 严格解析 Redis Stream ID。
   - 覆盖非法、负数、缺段、超长和字典序陷阱。
3. **实现 Event Store**
   - Key 必须由已校验的十进制字符串 Conversation ID 构造。
   - append 后设置 TTL；MAXLEN 使用配置值。
   - `read_after` 返回有序、不可变的事件记录。
4. **实现 SSE 生成器**
   - 首次进入先鉴权，再检查 Stream/Conversation 状态。
   - 循环执行短于 heartbeat 的 XREAD。
   - 区分“暂时没有新事件”和“Stream 已丢失/游标已被裁剪”。
   - 捕获客户端取消，仅结束当前生成器，不触碰 Agent Task Registry。
5. **实现 API Router**
   - 校验并选择 `after` 与 `Last-Event-ID`。
   - 返回 `text/event-stream`。
   - 设置 `Cache-Control: no-cache`，并添加关闭代理 buffering 所需的响应头。
6. **建立 Fake Producer 测试路径**
   - 使用固定 ID、Completion ID、时间戳和 Tool Call ID。
   - 可以在任意 fixture checkpoint 暂停，以测试断开和续接。
7. **完成自动化测试**
   - 单元测试负责游标和 wire serializer。
   - 集成测试必须连接真实 Redis，覆盖 XADD/XREAD/TTL/MAXLEN/重连。
8. **输出接线说明**
   - 明确总路由需要 include 的 router。
   - 明确 Agent Runner 应调用的 append/clear 接口。
   - 明确需要注入的 Redis、Conversation Reader 和配置项。

## 禁止越界

- 不实现或修改 LangChain Agent、Provider Adapter、Tool、Message 持久化和 Task Registry。
- 不从 LLM HTTP 响应直接向浏览器转发 SSE。
- 不允许 Middleware、Tool 或 Provider 直接操作 Redis；最终生产写入者仍只能是 Agent Runner。
- 不创建 Run、Execution、Checkpoint 数据表或 API。
- 不把 delta 写入 PostgreSQL。
- 不增加 Worker、任务队列、多副本租约或后端重启恢复。
- 不使用 `fakeredis` 作为集成验证结论；可以用于局部纯单元测试，但真实 Redis 测试不可省略。
- 不修改冻结 Schema 或 fixtures 来迁就实现。
- 不在本 Plan 中接入应用总路由、静态文件路由或 Docker 打包。

## 自动化验证

### Targeted

准备一个真实 Redis，并通过独立测试 DB 或专用 Key 前缀隔离：

```powershell
$env:TEST_REDIS_URL = "redis://127.0.0.1:6379/15"
uv run pytest backend/tests/unit/test_streaming*.py backend/tests/integration/test_sse*.py
```

必须自动覆盖：

- Redis ID 数值比较和非法输入。
- wire 格式、默认 message 与 named event。
- `after` 排他续读。
- `after` 与 `Last-Event-ID` 选择更新游标。
- 断开后 Fake Producer 继续向 Redis 写入。
- 重连只返回后续事件。
- heartbeat 不进入业务 reducer。
- TTL 刷新与 MAXLEN 裁剪。
- 游标落后、Stream 丢失和终态无 Stream 时只发送一次 reset。
- 跨用户访问在读取 Redis 前返回 `404`。
- `[DONE]` 只有一次。

### Full regression

```powershell
uv run pytest backend/tests
```

若完整测试需要尚未完成的 Agent 模块，可暂时标记为“上游未接线”，但本 Plan 的 targeted tests 必须全部通过，且不得以跳过真实 Redis 测试作为交付。

## 验收清单

- [x] Fake Producer 不依赖 LangChain，也能完整重放 happy-path fixture。
- [x] `RedisAgentEventSink` 实现冻结 Base 接口，生产代码中没有第二个直接 `XADD` 路径。
- [x] SSE 事件来自 Redis Stream，不绑定事件生产请求。
- [x] 刷新/重连可以从最后事件 ID 之后恢复。
- [x] 客户端断开不会取消生产者。
- [x] 默认 message 和 `agent.*` wire 格式符合冻结契约。
- [x] Redis Cursor 与 Completion ID 始终独立。
- [x] TTL、MAXLEN、heartbeat 和 reset 行为均有真实 Redis 测试。
- [x] SSE data 不包含 `provider_state`、Secret、DSN 或内部堆栈。
- [x] 未修改独占路径之外的业务文件。

## 交接说明

交接时必须提供：

- 实际修改文件清单。
- Targeted 与 full regression 的命令和结果。
- Router 导出符号、Event Store 接口以及依赖注入示例。
- Agent Runner 接入 append/clear 所需的最小调用说明。
- 尚未接入的共享路径清单，不得自行抢改。
- 对共享 fixtures 的覆盖矩阵。
- 任何协议歧义必须作为契约阻塞项列出，不能隐藏在实现默认值中。

## 实施结果与交接

> 完成日期：2026-07-26  
> Redis：7.4（Compose 真实服务）  
> 结果：P05 targeted、scoped Ruff 与 strict mypy 通过；无 Schema、配置或依赖变更

### 生产接口

- `RedisAgentEventSink(redis, conversation_id=..., event_ttl_seconds=...,
  stream_maxlen=...)` 是 conversation-scoped 的 P02 `BaseAgentEventSink` 实现，也是生产
  代码中唯一调用 `XADD` 的位置。`append()` 返回 Redis Stream ID；Agent envelope 的
  `conversation_id` 必须与 sink scope 一致。
- `ConversationEventStore` 提供 `read_after()`、`clear()`、`refresh_ttl()`、
  `exists()` 和 `first_id()`。注入的 redis-py client 必须使用
  `decode_responses=True`。
- `RedisStreamId.parse()` 只接受规范的 `<milliseconds>-<sequence>` 非负十进制格式，
  并按两个整数比较；`select_stream_cursor()` 从 `after` 和 `Last-Event-ID` 选择更新者。
- `ConversationStreamingService.get_state()` 先通过
  `BaseConversationStreamAccess` 校验 `user_id + conversation_id`，确认归属后才创建
  Redis 读取生成器。`stream()` 支持排他续读、heartbeat、终态关闭和四种冻结 reset
  reason。
- `build_events_router(service)` 从 `backend.app.api.v1` 导出，最终接线 Plan include
  后提供 `GET /api/v1/conversations/{conversation_id}/events`。响应包含
  `Cache-Control: no-cache` 和 `X-Accel-Buffering: no`。
- Runner 开始新 Loop 前调用同 conversation 的 `ConversationEventStore.clear()`，然后
  构造一个 `RedisAgentEventSink`，严格有序调用 `append()`；SSE 连接与 sink 生命周期
  无关。

公共入口通过 `backend.app.services` 与 `backend.app.api.v1` 的 `__init__.py` 导出，
没有新增 `Protocol` 或鸭子类型接口。

### Fixture 与真实 Redis 覆盖

- `FixtureEventProducer` 只在 `backend/tests/support/streaming/**`，通过生产 sink 分段
  写入事件，支持 checkpoint 后断开/续写。
- 集成测试直接解析 `docs/contracts/phase1/sse-golden.json` 的 text、assistant persisted、
  tool persisted 和 `[DONE]`；另补冻结 Schema 的 loop completed envelope。
- 真实 Redis 覆盖 XADD/XREAD 排他续读、TTL、近似 MAXLEN、heartbeat、断开后继续生产、
  重连、cursor expired、运行期 missing、终态 missing、corrupt entry、跨用户访问顺序、
  HTTP Router headers 和唯一 `[DONE]`。

### 实际验证

```text
TEST_REDIS_URL=redis://127.0.0.1:6379/15 \
uv run pytest backend/tests/unit/test_streaming.py \
  backend/tests/integration/test_sse_redis.py -q
# 21 passed

uv run ruff check backend/app/services backend/app/api/v1 \
  backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py \
  backend/tests/support/streaming
# All checks passed

uv run mypy backend/app/services backend/app/api/v1
# Success: no issues found in 4 source files
```

全仓 pytest 在并行实施窗口中曾命中 P07 的暂态 Ordered Batch 失败；P07 已修复。主 Agent
将在 P03/P06 稳定后、P05 单独提交前统一复跑全仓 pytest、Ruff 与 mypy，并补齐最终证据。

### 协议边界

- reset 是 Redis Stream 已不可读时的合成事件，使用合法游标 `0-0` 作为一次性 SSE ID；
  客户端收到后立即关闭并回到 HTTP/PG，不继续使用该游标。
- 冻结 `AgentEventEnvelope` 要求 `request_message_id`，而 P02
  `ConversationStreamState.request_message_id` 可空。没有任何历史 request 的新建 idle
  Conversation 无法构造合法 reset，因此直接关闭；有过 Agent Loop 的终态/缺流状态必须
  由最终 Conversation Reader 提供最近的 request Message ID。
- P05 未接入应用总 Router、Redis lifespan 或真实 Conversation Repository；这些共享路径
  由 P11 统一装配。

## P11 preflight 缺陷修复交接

> 修复日期：2026-07-26
> 范围：仅 P05 Stream 读取服务与真实 Redis 集成测试

- 修复 EventSink 单向 degraded 后 Redis 已有事件前缀、PostgreSQL 已进入终态时的静默
  EOF：`ConversationEventStore.last_entries()` 通过 `XREVRANGE` 查询并校验最新两条
  记录，按时间顺序返回给 Streaming Service 判断终态。
- 成功终态只接受 PostgreSQL `idle` 且 Redis 尾部严格为
  `agent.loop.completed → [DONE]`；失败终态只接受 PostgreSQL `failed` 且 Redis
  最后一条为 `agent.loop.failed`。其他已有 Stream 的终态尾部统一发送一次
  `agent.stream.reset(reason=terminal_stream_missing)` 后关闭。
- `[DONE]` 在读取时先暂存，待 PostgreSQL 终态与 Redis 成功尾部均确认后才写入 SSE；
  这避免非法或残缺尾部先让客户端结束、导致后续 reset 无法消费。失败路径仍不发送
  `[DONE]`。
- 无 Stream 的既有语义保持不变：running 返回 `stream_missing`，idle/failed 返回
  `terminal_stream_missing`。corrupt entry 仍返回 `corrupt_event`。
- 真实 Redis 新增覆盖：idle/failed + 部分前缀均 reset 一次；合法 success/failure
  尾部均正常关闭且不 reset；idle/failed 无 Stream 均保持原 reset 语义。测试全程使用
  Redis 阻塞读推进状态，没有固定 `sleep`。

实际验证：

```text
TEST_REDIS_URL=redis://127.0.0.1:6379/15 \
uv run pytest backend/tests/unit/test_streaming.py \
  backend/tests/integration/test_sse_redis.py -q
# 26 passed

uv run ruff check backend/app/services/streaming.py \
  backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py
# All checks passed

uv run mypy backend/app/services/streaming.py
# Success: no issues found in 1 source file
```

## 终态发送延迟修复交接（2026-08-16）

- 原实现读取到 `[DONE]` 后先暂存并无条件进入下一次阻塞 `XREAD`，只有该读取超时后才校验 PostgreSQL 终态和 Redis 尾部。默认 `heartbeat_seconds=15` 时额外等待约 12 秒。
- 现实现一旦当前 Redis 批次包含 `[DONE]`，立即执行原有 PostgreSQL `idle` 与 Redis `agent.loop.completed → [DONE]` 尾部校验；校验成功后发送 `[DONE]`，不再发起无意义的第二次阻塞读取。
- 冻结 SSE 协议、终态完整性校验、reset 语义和失败路径均未改变。
- 真实 Redis 回归测试使用生产 heartbeat 值并断言成功终态只调用一次 `read_after`；旧实现会稳定失败，修复后通过。

实际验证：

```text
uv run pytest backend/tests/unit/test_streaming.py backend/tests/integration/test_sse_redis.py -q
27 passed

uv run ruff check backend
All checks passed!

uv run mypy backend/app
Success: no issues found in 82 source files

env -u ALL_PROXY -u HTTPS_PROXY -u HTTP_PROXY -u all_proxy -u http_proxy -u https_proxy uv run pytest
257 passed
```
