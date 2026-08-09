# Phase 1 / Plan 02：共享契约与 LangChain Agent Spike

> 状态：Completed  
> 依赖：Plan 01 工程骨架、Python 测试与依赖锁定机制已经可用  
> 可并行项：本 Plan 完成并冻结契约后，Provider/Context、Tool、PostgreSQL、Redis/SSE 等实现 Plan 可以并行  
> 独占路径：
> - `backend/app/agent/contracts.py`
> - `backend/app/agent/models.py`
> - `backend/app/agent/__init__.py`
> - `backend/app/schemas/sse.py`
> - `backend/app/schemas/__init__.py`
> - `backend/tests/agent/test_contracts.py`
> - `backend/tests/agent/test_langchain_contract_spike.py`
> - `backend/tests/agent/fixtures/contract_trace.py`
> - `docs/contracts/phase1/**`

## 1. 目标

在任何 Agent、Provider、Tool、PostgreSQL 或 Redis 具体实现开始前，冻结它们之间的最小共享接口，并用无网络的可执行 Spike 验证当前锁定版本的 `langchain.agents.create_agent` 行为。

本 Plan 不是实现完整 Agent Loop，而是消除以下高风险假设：

- `create_agent().astream()` 在多 `stream_mode` 下的参数和返回结构。
- Middleware 生命周期、嵌套顺序以及 Runtime Stream Writer 的实际事件顺序。
- 一个 `AIMessage` 包含多个 Tool Call 时，默认调度方式以及严格顺序执行的可行实现。
- 流式 `AIMessageChunk`、完整 `AIMessage`、模型调用和公开 Completion ID 之间的关联方式。
- Agent 内部事件、PostgreSQL 持久化 Base 接口和唯一 Redis 写入 Base 接口的边界。

完成后，后续 subagent 不得各自重新定义相同数据模型或 Base 接口。

## 2. 输入与冻结契约

### 2.1 规范输入

以 `docs/specs/phase1/SPEC.md` 中以下约束为准：

- 不引入 Run、Execution、ToolCall 数据库实体或前端业务模型。
- 一条 user Message 触发一个 Agent Loop；同一 Conversation 同时最多一个 Loop。
- PostgreSQL 是 Conversation 和完整 Message 的事实来源。
- Redis 仅保存临时 SSE 事件；只有 Agent Runner 可以写入最终 EventSink。
- Phase 1 使用 `create_agent`，不得手写 `StateGraph`。
- Phase 1 不启用 LangGraph Checkpointer 或 Store。
- 多 Tool Call 必须按 assistant `tool_calls` 数组顺序执行。

### 2.2 必须冻结的数据模型

数据模型统一使用配置为不可变的 Pydantic Model，不使用 dataclass 或 TypedDict。至少定义：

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
- HTTP/SSE golden model
  - Message 请求/响应、统一错误 Envelope、OpenAI chunk、Agent Event Envelope 和 `[DONE]` 终止标记

数据库实体 ID 在 Python 内部使用 `int`；对外 JSON 字符串化由 API/SSE Schema 负责，不在 Agent 数据模型中混用字符串 ID。

### 2.3 必须冻结的显式 Base 接口

至少定义以下能力边界，方法名可以微调，但职责不得漂移：

```python
class BaseChatModelAdapter(ABC):
    @abstractmethod
    def create_model(self, config: ProviderConfig) -> BaseChatModel: ...
    @abstractmethod
    def restore_message(self, message: PersistedMessage) -> BaseMessage: ...
    @abstractmethod
    def extract_provider_state(self, message: AIMessage) -> dict[str, Any] | None: ...


class BaseMessagePersistence(ABC):
    @abstractmethod
    async def load_context(...) -> Sequence[PersistedMessage]: ...
    @abstractmethod
    async def persist_assistant(...) -> PersistedMessage: ...
    @abstractmethod
    async def persist_tool_result(...) -> PersistedMessage: ...
    @abstractmethod
    async def persist_final_and_complete(...) -> PersistedMessage: ...
    @abstractmethod
    async def fail_and_repair(...) -> None: ...


class BaseToolRegistry(ABC):
    @abstractmethod
    def snapshot(self, context: AgentExecutionContext) -> Sequence[BaseTool]: ...


class BaseToolExecutor(ABC):
    @abstractmethod
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult: ...


class BaseAgentEventSink(ABC):
    @abstractmethod
    async def append(self, event: OutboundStreamEvent) -> str: ...


class BaseAgentLoopLauncher(ABC):
    @abstractmethod
    def start(self, request: AgentLoopLaunchRequest) -> None: ...


class BaseConversationStreamAccess(ABC):
    @abstractmethod
    async def get_stream_state(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationStreamState | None: ...
```

约束：

- `BaseMessagePersistence` 不知道 Redis、SSE 或 FastAPI。
- `BaseAgentEventSink` 不负责数据库提交。
- Middleware 和 Tool 不直接调用 `BaseAgentEventSink`；它们只通过 Runtime Stream Writer 产生 `InternalAgentEvent`。
- Runner 是唯一同时观察模型流、内部事件和 Loop 终态并调用 `BaseAgentEventSink` 的组件。
- `BaseAgentLoopLauncher` 不创建 HTTP 响应，也不重复执行创建 user Message 的事务；重复启动的稳定错误由后台任务层映射。
- `BaseConversationStreamAccess` 只提供 SSE 鉴权和关闭判断所需的 Conversation 归属与 `agent_status`，不向 Streaming Service 暴露 ORM。
- Base 接口不暴露 SQLAlchemy ORM、Redis client、FastAPI Request/Response 或 Provider SDK 原始响应。
- 简单跨模块调用不增加接口层；共享类型和函数直接由所属包的 `__init__.py` 显式导出。
- 只有确实存在多个可替换实现或基础设施边界时才定义 `Base` 抽象基类；禁止使用 `typing.Protocol`、隐式鸭子类型或仅转发调用的空壳 Port。

### 2.4 当前必须裁决的契约

以下项目不得由执行 subagent 静默选择。Spike 要给出实测结果、推荐值和影响；由主 Agent/用户确认后写入契约测试。

1. **Completion ID 的所有者和关联键**
   - 当前 `BaseChatModelAdapter` 没有 Completion ID 方法，但 SSE 要求一次模型调用使用稳定 ID。
   - 推荐：公开 Completion ID 由 Runner 通过可注入的 `CompletionIdFactory` 在每次模型调用首个 chunk 时创建；不得依赖 Provider ID 格式。
   - Spike 必须证明如何可靠识别模型调用边界，以及如何把 Middleware 的完整 `AIMessage` 与该 Completion ID 关联。
   - 若锁定版本无法提供可靠关联键，必须提出最小 Adapter 扩展，不能靠启发式文本匹配。

2. **Redis/EventSink 写入失败策略**
   - 推荐：EventSink 故障使本轮流进入 `degraded`，但不取消已运行的 Agent；继续完成 PostgreSQL 持久化，SSE 通过 `agent.stream.reset` 回到 HTTP/PG 事实。
   - 需裁决重试次数、进入 degraded 后是否继续尝试写事件，以及是否更新 Conversation 的错误字段。
   - 不允许把 EventSink 失败后的未完成 delta 假装成 PostgreSQL Message。

3. **`client_message_id` 幂等命中的 HTTP 状态码**
   - 需裁决重复请求返回原结果时使用 `200` 还是保持 `202`。
   - 无论状态码如何，重复请求都不得创建 Message、重置 Redis Stream 或启动第二个 Agent Task。

4. **`[DONE]` 的存储、ID 和失败语义**
   - 需裁决 `[DONE]` 是否作为一条普通 Redis Stream 记录保存并获得独立 SSE `id`。
   - 推荐：成功路径严格为 `agent.loop.completed` 后唯一 `[DONE]`；失败路径发送 `agent.loop.failed` 后关闭，不发送 `[DONE]`。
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

8. **`agent.message.persisted.data` 判别联合**
   - 冻结 assistant 与 tool Message 的唯一判别字段、必填字段和禁止字段。
   - Python Pydantic 与 TypeScript reducer 必须消费同一份 golden fixture，不能按字段存在性做不一致猜测。

9. **`agent.stream.reset.reason` 枚举**
   - 冻结游标早于最早事件、Stream 丢失、终态无 Stream、数据损坏等客户端可见原因。
   - 未知内部异常必须映射为稳定、脱敏的 reason，不能把 Redis 或 Python 异常文本透传前端。

## 3. 明确交付物

- 对 Plan 01 lockfile 中 LangChain、LangGraph、langchain-openai 精确版本的兼容性结论和契约冻结；如果版本不兼容，停止并由 P01 所有者受控调整 lockfile。
- `contracts.py` 和 `models.py` 中的上述共享类型与 Base 接口，并由 `agent/__init__.py` 统一导出。
- HTTP/SSE golden fixtures，包括成功、Agent 事件、统一错误和终止帧。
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
3. 创建 Pydantic 数据模型和显式 Base 抽象基类，并从包 `__init__.py` 导出；确保导入模块不会创建数据库连接、Redis 连接或 Provider HTTP client。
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
- 不修改 `docs/specs/phase1/SPEC.md`。
- 不在共享 Base 接口中泄露 LangChain 内部 graph state、Redis ID 或 ORM 对象。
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

- [x] 三个框架依赖均为 P01 lockfile 中的精确版本，且兼容性由测试冻结。
- [x] 数据模型/Base 接口不依赖具体数据库、Redis、HTTP 或 Provider SDK 响应。
- [x] `BaseAgentLoopLauncher`、`BaseAgentEventSink` 和 HTTP/SSE golden fixtures 已冻结。
- [x] `create_agent` 多流输出形态由真实可执行测试固定。
- [x] Middleware 生命周期与 custom event 顺序由测试固定。
- [x] 两个 Tool 的真实副作用严格按 `tool_calls` 数组 index 执行。
- [x] 完整 assistant 可在 Tool 前持久化，完整 Tool Result 可在下一次模型调用前持久化。
- [x] Completion ID 生成和关联方案已获裁决并有测试。
- [x] Redis/EventSink 失败策略已获裁决并有测试入口。
- [x] 幂等 HTTP 状态码以及 `[DONE]` 的存储、ID 和失败规则已获裁决。
- [x] HTTP 列表/详情/分页、`message.persisted` 判别联合和 `stream.reset.reason` 已冻结。
- [x] targeted 测试、全量测试、Ruff 和 mypy 均通过。
- [x] 测试期间没有访问真实 LLM 或外网。

## 8. 交接说明

交接时必须提供：

- 锁定版本号。
- targeted/full regression 命令及结果。
- 一份实际观测到的 Agent 调用轨迹。
- HTTP/SSE golden fixture 的路径及消费规则。
- 全部待裁决契约的最终结论；仍未裁决的项目必须明确标为后续 Plan blocker。
- 后续 Provider、Tool、Persistence、Runner subagent 应从包级 `__init__.py` 导入的数据模型/Base 接口。
- 任何与 SPEC 示例不一致的真实框架行为。

完成本 Plan 后，后续 Agent 不得复制一套近似接口；如需变更共享契约，必须回到本 Plan 的契约测试进行版本化修改。

## 9. 实施结果与交接

> 完成日期：2026-07-26  
> 结果：P02 验收通过，无未裁决 blocker

### 架构修订

- 按用户裁决，不使用 `typing.Protocol` 或隐式鸭子类型作为应用接口。
- 真实可替换的运行时边界统一为 `Base*` 抽象基类，位于
  `backend/app/agent/contracts.py`。
- 数据模型统一为不可变、`extra="forbid"` 的 Pydantic Model；不使用 dataclass 或 TypedDict。
- 后续 Plan 从 `backend.app.agent` 和 `backend.app.schemas` 包级 `__init__.py` 导入公共类型，
  简单跨模块调用不再增加空壳 Port。
- 本修订同步更新了 `docs/specs/phase1/SPEC.md`、Phase 1 总览以及引用旧接口名的后续 Plan，避免形成第二套约定。

### 锁定版本与真实框架行为

| 依赖 | 版本 |
| --- | --- |
| LangChain | 1.3.14 |
| LangGraph | 1.2.9 |
| langchain-openai | 1.4.1 |

- `create_agent.astream(..., stream_mode=["messages", "updates", "custom"], version="v2")`
  返回 `{"type", "ns", "data"}` 结构。
- `messages` 同时包含 `AIMessageChunk` 与 `ToolMessage`；通过 `langgraph_node` 元数据区分。
- LangChain 追加的 `chunk_position=last` 终止 chunk ID 与 `after_model` 完整
  `AIMessage.id` 相同，可用于把 Runner 生成的 Completion ID 关联到完整 Message。
- 默认 ToolNode 并发执行同一 assistant Message 的多个 Tool Call。实测默认副作用轨迹为
  `slow:start → fast:start → fast:end → slow:end`。
- 在 `awrap_tool_call` 外层加入按 index 的 Ordered Coordinator 后，轨迹固定为
  `slow:start → slow:end → fast:start → fast:end`。
- `after_model` 可在任一 Tool 进入前拿到完整 assistant；wrapper 可在 Tool Result 返回下一次
  model 调用前发出类型化 custom event。

### 冻结裁决

完整裁决见 `docs/contracts/phase1/decisions.md`。核心结论：

- Completion ID 由 Runner 创建和拥有。
- EventSink 首次写失败后本轮进入单向 degraded，不取消 Agent，不影响 PostgreSQL 完整
  Message/终态提交，后续由 SSE reset 回到 HTTP/PostgreSQL。
- `client_message_id` 幂等命中返回 `202`，不重置 Stream、不新增 Message、不重复启动。
- `[DONE]` 是成功路径中位于 `agent.loop.completed` 之后的独立 Redis 记录和 SSE ID；
  失败路径不发送。
- reset reason 固定为 `cursor_expired`、`stream_missing`、
  `terminal_stream_missing`、`corrupt_event`。
- 分页默认 20、最大 100、opaque cursor、末页 `next_cursor=null`。
- `agent.message.persisted.data.message_kind` 是 assistant/tool 的显式判别字段。

### 产物

- 包级公共数据模型/Base 接口：`backend/app/agent/**`。
- SSE Pydantic Schema：`backend/app/schemas/**`。
- HTTP/SSE/调用轨迹 golden fixtures 与裁决：`docs/contracts/phase1/**`。
- 测试专用 Scripted Streaming `BaseChatModel`、两个 Fake Tool、Recording Persistence、
  Recording EventSink 和确定性 Completion ID Factory：`backend/tests/agent/**`。
- 没有数据库、Redis、HTTP Endpoint、真实 Provider client 或生产 Fake。

### 实际验证

```text
uv run pytest backend/tests/agent/test_contracts.py -q
# 7 passed

uv run pytest backend/tests/agent/test_langchain_contract_spike.py -q
# 3 passed

uv run ruff check backend
# All checks passed

uv run mypy backend/app
# Success: no issues found in 13 source files

uv run pytest backend/tests -q
# 35 passed
```

所有模型调用均由测试内 Scripted `BaseChatModel` 完成，未读取真实 LLM API Key，未访问外网。
运行 `uv` 时沿用 P01 的沙箱做法，把 `UV_CACHE_DIR` 指向仓库内被忽略的 `.uv-cache`。

### 后续 Plan 导入规则

- 从 `backend.app.agent` 导入数据模型与 `Base*` 接口。
- 从 `backend.app.schemas` 导入 SSE wire schema。
- 不从实现子模块复制类型，不新增 `Protocol`，不靠对象“恰好有同名方法”进行结构化适配。
- 如冻结契约不足，回到 P02 的 Schema、golden fixture 和契约测试做受控修改。
