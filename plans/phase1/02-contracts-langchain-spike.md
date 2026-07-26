# Phase 1 / Plan 02：共享契约与 LangChain Agent Spike

> 状态：Planned  
> 依赖：Plan 01 工程骨架、Python 测试与依赖锁定机制已经可用  
> 可并行项：本 Plan 完成并冻结契约后，Provider/Context、Tool、PostgreSQL、Redis/SSE 等实现 Plan 可以并行  
> 独占路径：
> - `backend/app/agent/contracts.py`
> - `backend/app/agent/dto.py`
> - `backend/app/schemas/sse.py`
> - `backend/tests/agent/test_contracts.py`
> - `backend/tests/agent/test_langchain_contract_spike.py`
> - `backend/tests/agent/fixtures/contract_trace.py`
> - `contracts/phase1/**`

## 1. 目标

在任何 Agent、Provider、Tool、PostgreSQL 或 Redis 具体实现开始前，冻结它们之间的最小共享接口，并用无网络的可执行 Spike 验证当前锁定版本的 `langchain.agents.create_agent` 行为。

本 Plan 不是实现完整 Agent Loop，而是消除以下高风险假设：

- `create_agent().astream()` 在多 `stream_mode` 下的参数和返回结构。
- Middleware 生命周期、嵌套顺序以及 Runtime Stream Writer 的实际事件顺序。
- 一个 `AIMessage` 包含多个 Tool Call 时，默认调度方式以及严格顺序执行的可行实现。
- 流式 `AIMessageChunk`、完整 `AIMessage`、模型调用和公开 Completion ID 之间的关联方式。
- Agent 内部事件、PostgreSQL 持久化 Port 和唯一 Redis 写入 Port 的边界。

完成后，后续 subagent 不得各自重新定义相同 DTO 或 Protocol。

## 2. 输入与冻结契约

### 2.1 规范输入

以 `SPEC.md` 中以下约束为准：

- 不引入 Run、Execution、ToolCall 数据库实体或前端业务模型。
- 一条 user Message 触发一个 Agent Loop；同一 Conversation 同时最多一个 Loop。
- PostgreSQL 是 Conversation 和完整 Message 的事实来源。
- Redis 仅保存临时 SSE 事件；只有 Agent Runner 可以写入最终 EventSink。
- Phase 1 使用 `create_agent`，不得手写 `StateGraph`。
- Phase 1 不启用 LangGraph Checkpointer 或 Store。
- 多 Tool Call 必须按 assistant `tool_calls` 数组顺序执行。

### 2.2 必须冻结的 DTO

DTO 应使用不可变 dataclass、TypedDict 或 Pydantic Model；选择一种后保持统一。至少定义：

- `AgentExecutionContext`
  - `user_id: int`
  - `conversation_id: int`
  - `request_message_id: int`
- `PersistedMessage`
  - 覆盖 role、content、tool_calls、tool_call_id、request_message_id、provider_state、sequence_no
- `ProviderConfig`
  - Provider、compatibility profile、model、base URL、超时、重试等非 Secret 展示字段
- `ToolInvocation`
  - `tool_call_id`、`name`、原始 arguments、数组 `index`、Execution Context
- `ToolExecutionResult`
  - success/error、模型可见的脱敏 content、稳定 error code
- `InternalAgentEvent`
  - 至少覆盖 message persisted、tool started/completed/failed
- `OutboundStreamEvent`
  - Runner 交给 EventSink 的 Provider-neutral 输出；不得包含 Redis Stream ID
- `AgentLoopLaunchRequest`
  - HTTP/Service 提交 user Message 后交给后台执行层的最小启动参数
- HTTP/SSE golden DTO
  - Message 请求/响应、统一错误 Envelope、OpenAI chunk、Harness Event Envelope 和 `[DONE]` 终止标记

数据库实体 ID 在 Python 内部使用 `int`；对外 JSON 字符串化由 API/SSE Schema 负责，不在 Agent DTO 中混用字符串 ID。

### 2.3 必须冻结的 Protocol

至少定义以下能力边界，方法名可以微调，但职责不得漂移：

```python
class ChatModelAdapter(Protocol):
    def create_model(self, config: ProviderConfig) -> BaseChatModel: ...
    def restore_message(self, message: PersistedMessage) -> BaseMessage: ...
    def extract_provider_state(self, message: AIMessage) -> dict[str, Any] | None: ...


class MessagePersistencePort(Protocol):
    async def load_context(...) -> Sequence[PersistedMessage]: ...
    async def persist_assistant(...) -> PersistedMessage: ...
    async def persist_tool_result(...) -> PersistedMessage: ...
    async def persist_final_and_complete(...) -> PersistedMessage: ...
    async def fail_and_repair(...) -> None: ...


class ToolRegistryPort(Protocol):
    def snapshot(self, context: AgentExecutionContext) -> Sequence[BaseTool]: ...


class ToolExecutorPort(Protocol):
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult: ...


class AgentEventSink(Protocol):
    async def append(self, event: OutboundStreamEvent) -> str: ...


class AgentLoopLauncher(Protocol):
    async def start(self, request: AgentLoopLaunchRequest) -> None: ...


class ConversationStreamAccessPort(Protocol):
    async def get_stream_state(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationStreamState | None: ...
```

约束：

- `MessagePersistencePort` 不知道 Redis、SSE 或 FastAPI。
- `AgentEventSink` 不负责数据库提交。
- Middleware 和 Tool 不直接调用 `AgentEventSink`；它们只通过 Runtime Stream Writer 产生 `InternalAgentEvent`。
- Runner 是唯一同时观察模型流、内部事件和 Loop 终态并调用 `AgentEventSink` 的组件。
- `AgentLoopLauncher` 不创建 HTTP 响应，也不重复执行创建 user Message 的事务；重复启动的稳定错误由后台任务层映射。
- `ConversationStreamAccessPort` 只提供 SSE 鉴权和关闭判断所需的 Conversation 归属与 `agent_status`，不向 Streaming Service 暴露 ORM。
- Protocol 不暴露 SQLAlchemy ORM、Redis client、FastAPI Request/Response 或 Provider SDK 原始响应。

### 2.4 当前必须裁决的契约

以下项目不得由执行 subagent 静默选择。Spike 要给出实测结果、推荐值和影响；由主 Agent/用户确认后写入契约测试。

1. **Completion ID 的所有者和关联键**
   - 当前 `ChatModelAdapter` Protocol 没有 Completion ID 方法，但 SSE 要求一次模型调用使用稳定 ID。
   - 推荐：公开 Completion ID 由 Runner 通过可注入的 `CompletionIdFactory` 在每次模型调用首个 chunk 时创建；不得依赖 Provider ID 格式。
   - Spike 必须证明如何可靠识别模型调用边界，以及如何把 Middleware 的完整 `AIMessage` 与该 Completion ID 关联。
   - 若锁定版本无法提供可靠关联键，必须提出最小 Adapter 扩展，不能靠启发式文本匹配。

2. **Redis/EventSink 写入失败策略**
   - 推荐：EventSink 故障使本轮流进入 `degraded`，但不取消已运行的 Agent；继续完成 PostgreSQL 持久化，SSE 通过 `harness.stream.reset` 回到 HTTP/PG 事实。
   - 需裁决重试次数、进入 degraded 后是否继续尝试写事件，以及是否更新 Conversation 的错误字段。
   - 不允许把 EventSink 失败后的未完成 delta 假装成 PostgreSQL Message。

3. **`client_message_id` 幂等命中的 HTTP 状态码**
   - 需裁决重复请求返回原结果时使用 `200` 还是保持 `202`。
   - 无论状态码如何，重复请求都不得创建 Message、重置 Redis Stream 或启动第二个 Agent Task。

4. **`[DONE]` 的存储、ID 和失败语义**
   - 需裁决 `[DONE]` 是否作为一条普通 Redis Stream 记录保存并获得独立 SSE `id`。
   - 推荐：成功路径严格为 `harness.loop.completed` 后唯一 `[DONE]`；失败路径发送 `harness.loop.failed` 后关闭，不发送 `[DONE]`。
   - 需要冻结 Agent EventSink、SSE Endpoint 和前端 reducer 均可依赖的唯一规则。

5. **多 Tool Call 严格顺序**
   - 需实测默认 ToolNode 是否并发调度。
   - 推荐在 `after_model` 注册 `tool_call_id -> index`，每个 Tool wrapper 进入共享 Ordered Coordinator 后才执行副作用。
   - 必须证明“先声明的慢 Tool、后声明的快 Tool”仍按 index 开始和完成；不得仅依赖 `parallel_tool_calls=false`。

6. **流 API 版本**
   - 实测锁定版本应使用 `astream(..., stream_mode=[...])`、`astream_events(version="v2")`，还是其他签名。
   - SPEC 中的示例不能代替可执行测试；后续实现只使用测试证明可用的调用方式。

7. **HTTP 列表、详情和分页的完整 JSON**
   - 冻结 Conversation/Message 的列表 Envelope、详情字段、opaque cursor、默认/最大页大小和下一页表示。
   - 冻结所有实体 ID 为十进制字符串，以及 `provider_state`、内部 `metadata` 永不进入公开响应。

8. **`harness.message.persisted.data` 判别联合**
   - 冻结 assistant 与 tool Message 的唯一判别字段、必填字段和禁止字段。
   - Python Pydantic 与 TypeScript reducer 必须消费同一份 golden fixture，不能按字段存在性做不一致猜测。

9. **`harness.stream.reset.reason` 枚举**
   - 冻结游标早于最早事件、Stream 丢失、终态无 Stream、数据损坏等客户端可见原因。
   - 未知内部异常必须映射为稳定、脱敏的 reason，不能把 Redis 或 Python 异常文本透传前端。

## 3. 明确交付物

- 对 Plan 01 lockfile 中 LangChain、LangGraph、langchain-openai 精确版本的兼容性结论和契约冻结；如果版本不兼容，停止并由 P01 所有者受控调整 lockfile。
- `contracts.py` 和 `dto.py` 中的上述共享类型与 Protocol。
- HTTP/SSE golden fixtures，包括成功、Harness 事件、统一错误和终止帧。
- 一个 Scripted Streaming `BaseChatModel`，至少支持：
  - 第一次模型调用分片生成两个 Function Tool Call。
  - 第二次模型调用流式生成最终文本。
  - 可注入模型异常。
- 两个无业务副作用的 Fake Tool；第一个故意更慢，用于验证执行顺序。
- 一个只记录调用的 Fake Message Persistence Port。
- 一个只记录事件的 Fake EventSink。
- 一组稳定的预期调用轨迹 fixture。
- 对所有“必须裁决的契约”形成明确结论；未获确认的项目保持测试 skipped/xfail 并写清 blocker，不得自行隐藏默认值。

## 4. 实施步骤

1. 检查 Plan 01 生成的 Python 工程、测试命令和 lockfile，读取并记录三个框架包的精确版本；本 Plan 不自行修改 P01 独占的依赖文件。
2. 用契约测试冻结当前 LangChain、LangGraph 和 langchain-openai 版本；如 Spike 证明不兼容，报告最小复现并请求 P01 所有者受控调整。
3. 创建纯接口 DTO/Protocol，确保导入模块不会创建数据库连接、Redis 连接或 Provider HTTP client。
4. 实现测试内 Scripted Model、Fake Tools、Fake Ports 和可注入 Clock/ID Factory。
5. 使用真实 `create_agent` 运行：
   - `messages`
   - `updates`
   - `custom`
   三类流，并把返回对象类型、元数据和顺序写成断言。
6. 添加观测 Middleware，记录 `before_agent`、`before_model`、`after_model`、`wrap_tool_call`、`after_agent` 进入和退出顺序。
7. 让一个 assistant Message 同时返回两个 Tool Call，验证默认行为，再验证 Ordered Coordinator 方案。
8. 验证完整 `AIMessage` 在 Tool 真正执行前可由 Middleware 获得，Tool Result 在交回下一次模型调用前可被 Middleware 截获。
9. 验证 Runtime Stream Writer 的 custom event 能被 Runner 所在的同一个异步迭代器观察，且不会要求 Middleware 直接接触 Redis。
10. 固化 HTTP/SSE golden fixtures、最终调用轨迹和裁决结果，运行 targeted 与 full regression。

## 5. 禁止越界

- 不实现 SQLAlchemy Model、Migration 或真实 Repository。
- 不实现 Redis、SSE Endpoint、HTTP API、TaskRegistry 或前端。
- 不调用真实 OpenAI、DeepSeek、Qwen 或任何其他外部模型。
- 不添加 Checkpointer、Store、Worker、S3、OpenSandbox 或业务 Tool。
- 不手写 `StateGraph`。
- 不修改 `SPEC.md`。
- 不在共享 Protocol 中泄露 LangChain 内部 graph state、Redis ID 或 ORM 对象。
- 不修改 `pyproject.toml`、lockfile 或其他 P01 独占文件。
- 除列出的独占路径外，不修改其他文件；如必须扩大范围，先停止并向主 Agent说明。

## 6. 自动化验证

### 6.1 Targeted

从仓库根目录执行：

```bash
uv run pytest backend/tests/agent/test_contracts.py -q
uv run pytest backend/tests/agent/test_langchain_contract_spike.py -q
```

测试必须通过 Scripted Model 和 Fake Tool 完成，不得读取真实 LLM API Key，不得发起外网请求。建议在测试中把常见 HTTP client 出口替换为立即失败的 stub，以证明没有意外网络访问。

### 6.2 Full regression

```bash
uv run pytest backend/tests -q
uv run ruff check backend
uv run mypy backend/app
```

如果 Plan 01 冻结了不同的全量命令，以 Plan 01 为准，但必须同时报告 targeted 和 full regression 的结果。

## 7. 验收清单

- [ ] 三个框架依赖均为 P01 lockfile 中的精确版本，且兼容性由测试冻结。
- [ ] DTO/Protocol 不依赖具体数据库、Redis、HTTP 或 Provider SDK 响应。
- [ ] `AgentLoopLauncher`、`AgentEventSink` 和 HTTP/SSE golden fixtures 已冻结。
- [ ] `create_agent` 多流输出形态由真实可执行测试固定。
- [ ] Middleware 生命周期与 custom event 顺序由测试固定。
- [ ] 两个 Tool 的真实副作用严格按 `tool_calls` 数组 index 执行。
- [ ] 完整 assistant 可在 Tool 前持久化，完整 Tool Result 可在下一次模型调用前持久化。
- [ ] Completion ID 生成和关联方案已获裁决并有测试。
- [ ] Redis/EventSink 失败策略已获裁决并有测试入口。
- [ ] 幂等 HTTP 状态码以及 `[DONE]` 的存储、ID 和失败规则已获裁决。
- [ ] HTTP 列表/详情/分页、`message.persisted` 判别联合和 `stream.reset.reason` 已冻结。
- [ ] targeted 测试、全量测试、Ruff 和 mypy 均通过。
- [ ] 测试期间没有访问真实 LLM 或外网。

## 8. 交接说明

交接时必须提供：

- 锁定版本号。
- targeted/full regression 命令及结果。
- 一份实际观测到的 Agent 调用轨迹。
- HTTP/SSE golden fixture 的路径及消费规则。
- 全部待裁决契约的最终结论；仍未裁决的项目必须明确标为后续 Plan blocker。
- 后续 Provider、Tool、Persistence、Runner subagent 应导入的 DTO/Protocol 路径。
- 任何与 SPEC 示例不一致的真实框架行为。

完成本 Plan 后，后续 Agent 不得复制一套近似接口；如需变更共享契约，必须回到本 Plan 的契约测试进行版本化修改。
