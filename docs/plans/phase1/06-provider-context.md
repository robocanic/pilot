# Phase 1 / Plan 06：OpenAI-compatible Provider Adapter 与 Context Builder

> 状态：Completed（P06 范围；全量回归待并行 P03 修复后由主 Agent 复验）  
> 依赖：Plan 02 共享数据模型/Base 接口与 LangChain Spike 已完成；Provider/Profile 配置 Schema 已由基础配置 Plan 提供或接口已经冻结
> 可并行项：可与 PostgreSQL Repository、Redis/SSE、Tool Registry 和前端 Plan 并行；不得与 Plan 02 同时修改共享契约  
> 独占路径：
> - `backend/app/agent/providers/**`
> - `backend/app/agent/context.py`
> - `backend/app/schemas/provider.py`
> - `backend/tests/agent/providers/**`
> - `backend/tests/agent/test_context.py`
> - `backend/tests/fakes/llm.py`

## 1. 目标

实现 Phase 1 唯一生产 Provider：OpenAI-compatible Chat Completions Adapter，并建立 PostgreSQL `PersistedMessage` 到 LangChain Message 的安全上下文转换边界。

该 Plan 只负责：

- 根据显式 compatibility profile 创建标准 `BaseChatModel`。
- 恢复 Provider 协议继续调用所必需的私有消息状态。
- 从完整 `AIMessage` 提取允许持久化的 continuation state。
- 按 `sequence_no` 构造上下文，并保证 assistant Tool Call 与 Tool Message 不被截断拆散。
- 提供后续 Agent Runner 使用的可控 Fake Streaming Model/Adapter。

该 Plan 不负责 Agent Loop、Tool 执行、PostgreSQL 写入、SSE 序列化或 Redis。

## 2. 输入与冻结契约

### 2.1 输入

- Plan 02 的：
  - `BaseChatModelAdapter`
  - `ProviderConfig`
  - `PersistedMessage`
  - Scripted Model 所需的最小测试约定
- 配置项：
  - `llm.provider`
  - `llm.compatibility_profile`
  - `llm.model`
  - `llm.base_url`
  - `llm.api_key`
  - `llm.request_timeout_seconds`
  - `llm.max_retries`
  - `agent.context_message_limit`
- Message 存储约束：
  - `content`
  - `tool_calls`
  - `tool_call_id`
  - `provider_state`
  - `sequence_no`

### 2.2 冻结契约

`BaseChatModelAdapter` 必须继续满足：

```python
class BaseChatModelAdapter(ABC):
    @abstractmethod
    def create_model(self, config: ProviderConfig) -> BaseChatModel: ...
    @abstractmethod
    def restore_message(self, message: PersistedMessage) -> BaseMessage: ...
    @abstractmethod
    def extract_provider_state(self, message: AIMessage) -> dict[str, Any] | None: ...
```

除非 Plan 02 已裁决由 Adapter 负责模型调用/Completion ID 归一化，否则本 Plan 不新增公开 Completion ID 协议。

必须显式支持以下 compatibility profile：

| Profile | 目标 |
| --- | --- |
| `openai` | OpenAI Chat Completions 明确支持的参数集合 |
| `deepseek` | DeepSeek Chat Completions 与 reasoning continuation state |
| `qwen` | Qwen OpenAI-compatible Chat Completions 的明确公共能力 |
| `custom` | 最保守的 Chat Completions 公共子集 |

约束：

- 不得根据 `base_url` 猜测 Provider 类型。
- Profile 决定可发送参数、Tool/Reasoning 字段映射和允许保存的 `provider_state`。
- `provider_state` 是服务端私有数据，不得进入普通 API、SSE、日志或错误文本。
- Adapter 返回 LangChain `BaseMessage`，不得把 OpenAI SDK 原始响应对象传给业务层。
- API Key 只用于构造服务端模型 client，不得进入 Pydantic 模型 repr、日志或测试快照。

### 2.3 Context Builder 契约

Context Builder 输入为已按 Conversation 过滤的 `PersistedMessage` 序列，输出为：

```python
Sequence[BaseMessage]
```

规则：

- 只接收 `status=normal` 的完整 Message；过滤责任属于 Repository，Context Builder 仍需防御性校验。
- 严格按 `sequence_no` 排序，发现重复或逆序数据必须失败，不能偷偷重新解释历史。
- role 映射：
  - user → `HumanMessage`
  - assistant → `AIMessage`
  - tool → `ToolMessage`
- assistant 的完整 `tool_calls` 必须恢复。
- Tool Message 的 `tool_call_id` 必须匹配仍在上下文中的 assistant Tool Call。
- 截断采用“消息组”边界；一个 assistant Tool Call Message 及其全部 Tool Message 是不可拆分组。
- 如果最近消息限制无法容纳一个完整组，宁可舍弃整个组，也不能留下悬空 Tool Call。
- Phase 1 不做摘要、不写回压缩结果，也不加载 LangGraph Store。

## 3. 明确交付物

- `providers/base.py`
  - Adapter 注册/查找边界及稳定错误类型。
- `providers/profiles.py`
  - 四个 profile 的显式能力和允许参数表。
- `providers/openai_chat_completions.py`
  - 使用 `langchain-openai` 创建 `BaseChatModel` 的生产 Adapter。
- `context.py`
  - Persisted Message → LangChain Message 转换。
  - 完整消息组截断算法。
- `backend/tests/fakes/llm.py`
  - 可脚本化的 Streaming `BaseChatModel`。
  - Fake `BaseChatModelAdapter` 实现。
  - 支持 Tool Call 分片、最终文本、usage、finish reason、provider_state 和异常注入。
- Provider/Profile/Context 的单元测试，不访问真实外部服务。

## 4. 实施步骤

1. 从 `backend.app.agent` 导入 Plan 02 已冻结的 Base 接口和数据模型，不复制定义。
2. 定义 Profile 能力矩阵和稳定配置错误码，例如：
   - 未知 Provider/Profile。
   - 缺少模型名或 API Key。
   - 必需的 streaming/function-tools 能力缺失。
   - 不支持的可选参数。
3. 实现模型构造：
   - 只把当前 profile 允许的参数传给 `langchain-openai`。
   - 明确设置 model、base URL、timeout、retries 和 streaming。
   - 避免把 Secret 暴露在异常或 repr 中。
4. 实现 `restore_message`：
   - 恢复标准 role/content/tool calls。
   - 仅将当前 profile 允许的私有 continuation state 放入 LangChain Message 的服务端字段。
   - 切换 profile 时不盲目转发旧 Provider 私有状态。
5. 实现 `extract_provider_state`：
   - 白名单提取确实需要后续回传的状态。
   - DeepSeek reasoning continuation state 需有针对性测试。
   - 不保存完整原始响应、隐藏推理、API Key 或异常堆栈。
6. 实现 Context Builder 和消息组截断。
7. 实现共享 Fake Model/Adapter；测试代码可读取脚本化响应，但不得发起 HTTP。
8. 为所有 profile、role 映射、私有状态和截断边界添加 targeted 测试。

## 5. 禁止越界

- 不实现 `create_agent` Factory、Middleware、Runner 或 TaskRegistry。
- 不执行 Tool，不创建业务 Tool。
- 不连接 PostgreSQL 或 Redis，不实现 Repository。
- 不定义 HTTP/SSE Schema，不生成 `chat.completion.chunk`。
- 不访问真实 OpenAI、DeepSeek、Qwen 或其他模型服务。
- 不添加 Anthropic、Gemini、Responses API SDK。
- 不实现 Memory、Summarization、Checkpointer 或 Store。
- 不修改 Plan 02 的共享 Base 接口；如果现有契约不足，先报告并由主 Agent回到 Plan 02 裁决。
- 不修改 `docs/specs/phase1/SPEC.md`、全局依赖或独占路径之外的文件。

## 6. 自动化验证

### 6.1 Targeted

```bash
uv run pytest backend/tests/agent/providers -q
uv run pytest backend/tests/agent/test_context.py -q
```

测试必须：

- monkeypatch 模型构造或使用 Fake Adapter 检查传参。
- 在任何意外 HTTP 请求发生时立即失败。
- 不读取真实 `llm.api_key`。
- 对 Secret、`provider_state` 和 reasoning 字段做负向泄漏断言。

至少覆盖：

- 四个 profile 的允许/禁止参数。
- 不通过 Base URL 猜测 profile。
- user/assistant/tool 消息恢复。
- 分片 Tool arguments 所形成的完整 `AIMessage` 私有状态提取。
- DeepSeek continuation state 的保存与恢复。
- 切换 Provider 时丢弃不兼容私有状态。
- 上下文截断不拆 assistant/tool 组。
- 重复 sequence、悬空 Tool Message 和缺失 Tool Result 的错误路径。

### 6.2 Full regression

```bash
uv run pytest backend/tests -q
uv run ruff check backend
uv run mypy backend/app
```

如果基础工程定义了统一脚本，使用统一脚本并同时报告上述 Provider targeted suite 的结果。

## 7. 验收清单

- [x] `openai_chat_completions` Adapter 返回标准 `BaseChatModel`。
- [x] `openai/deepseek/qwen/custom` 均有显式 Profile，不依赖 URL 猜测。
- [x] 各 Profile 只发送允许参数。
- [x] `provider_state` 白名单提取、可恢复且不向外泄漏。
- [x] Context 严格按 `sequence_no` 构建。
- [x] 上下文限制不会拆散 assistant Tool Call 与匹配的 Tool Message。
- [x] Fake Streaming Model 可供 Plan 08 完成至少两次模型调用和一次 Tool Call。
- [ ] targeted、Ruff、mypy 已通过；全量回归中的 9 个失败来自并行 P03 的
  PostgreSQL enum 暂态，待 P03 稳定后由主 Agent 统一复验。
- [x] 测试未访问真实 LLM 或外网。

## 8. 交接说明

交接给 Plan 08 时必须说明：

- 生产 Adapter 和 Fake Adapter 的构造入口。
- Profile 能力矩阵及当前明确不支持的参数。
- `provider_state` 在 LangChain Message 中使用的字段位置。
- Context Builder 的调用方式、截断语义和稳定异常。
- Fake Model 如何脚本化 Tool Call、文本、异常和私有状态。
- targeted/full regression 的实际结果。

如发现某 Provider 的实际协议无法通过当前 `BaseChatModel` 边界表达，不得把 SDK 原始响应泄漏给 Runner；应报告契约缺口并回到 Plan 02 扩展 Provider-neutral 数据模型。

## 9. 实施结果与交接

> 完成日期：2026-07-26  
> 结果：P06 独占范围实现和 targeted 验收完成；未修改 P02 契约、全局依赖或其他 Plan 路径

### 构造与导入入口

- 生产 Provider 从 `backend.app.agent.providers` 包级导入：
  - `OpenAIChatCompletionsAdapter(profile)`
  - `create_provider_registry()`
  - `ProviderAdapterRegistry`
  - `get_profile_capabilities()` / `list_profile_capabilities()`
- Context Builder 是简单跨模块函数，不新增 Port/Base；当前按 P06 独占范围从
  `backend.app.agent.context` 导入 `build_context` 和 `ContextBuildError`。
  P06 未越界修改由 P02 独占的 `backend/app/agent/__init__.py`。
- Plan 08 的测试 Fake 从 `backend.tests.fakes.llm` 导入
  `ScriptedStreamingChatModel`、`FakeChatModelAdapter` 及 `Scripted*` Pydantic
  脚本模型。
- 没有 `Protocol` 或隐式鸭子类型；生产和 Fake Adapter 都显式继承
  `BaseChatModelAdapter`。

### Profile 能力与模型参数

四个 profile 都显式支持 Phase 1 必需的 streaming 与 Function Tools，只暴露保守的
Chat Completions 公共请求集合：`model`、`messages`、`stream`、`tools`、
`tool_choice`。构造时固定：

- `streaming=True`
- `stream_usage=False`
- `use_responses_api=False`
- 显式 model、base URL、request timeout、max retries 与 SecretStr API key

差异如下：

| Profile | continuation state | 明确不支持的 Phase 1 可选项 |
| --- | --- | --- |
| `openai` | 无 | `reasoning_content`、provider-specific `extra_body` |
| `deepseek` | `reasoning_content` | `parallel_tool_calls`、`strict`、`reasoning_effort` |
| `qwen` | 无 | `enable_thinking`、`incremental_output`、`reasoning_content` |
| `custom` | 无 | `enable_thinking`、`parallel_tool_calls`、`reasoning_content`、`strict` |

Profile 只由显式配置选择，不检查或猜测 `base_url`。配置、注册和初始化失败使用
`ProviderConfigurationError.code` 的稳定、脱敏错误码。

### `provider_state` 与 DeepSeek

- DeepSeek Tool Call assistant 的私有状态持久化为：

  ```text
  {
    "compatibility_profile": "deepseek",
    "reasoning_content": "..."
  }
  ```

- 恢复到 LangChain 时只放入
  `AIMessage.additional_kwargs["reasoning_content"]`；切换到其他 profile 或 profile
  标记不匹配时直接丢弃。
- `langchain-openai` 1.4.1 的通用 `ChatOpenAI` 会丢弃第三方
  `reasoning_content`。P06 用局部 `_DeepSeekChatOpenAI` 边界只补齐：
  - streaming response delta → `AIMessageChunk.additional_kwargs`
  - restored `AIMessage.additional_kwargs` → DeepSeek request message
- 只在完整 assistant 含 Tool Call、确实还需继续调用模型时提取该状态；原始响应、
  API key、traceback 和任意其他 additional kwargs 均不持久化。
- Fake 另外支持脚本化通用 `ProviderState`，位置为
  `AIMessage.additional_kwargs["provider_state"]`，仅用于后续无网络测试。

### Context Builder

调用方式：

```python
messages = build_context(
    persisted_messages,
    adapter=adapter,
    message_limit=settings.agent.context_message_limit,
)
```

语义：

- 不重排输入；`sequence_no` 重复或逆序以 `invalid_message_sequence` 失败。
- 防御性校验所有 Message 属于同一 `user_id` / `conversation_id`。
- assistant Tool Call Message 与其全部 Tool Message 构成不可拆组；悬空 Tool
  Message、重复 Tool Call ID、未知结果或缺失结果均使用稳定
  `ContextBuildError.code` 失败。
- 从最近消息组向前装入预算；遇到放不下的整组即停止，绝不留下悬空 Tool Call。
- 不做摘要、压缩、Store 或写回。

冻结的 `PersistedMessage` 模型没有 `status` 字段。按主 Agent 裁决，它表示 Repository
已经过滤出的 `status=normal` 完整 Agent Message；P06 不凭空扩改 P02 数据模型，也无法对
模型中不存在的 status 做二次校验。Context 对现有模型能表达的归属、顺序与 Tool
组不变量全部做防御性校验。

### Fake 脚本能力

`ScriptedStreamingChatModel` 的脚本步骤支持：

- 多次模型调用与每次稳定 `message_id`
- 一个或多个 Tool Call 及任意 arguments 分片
- 最终文本分片和可配置 finish reason
- usage token 数据
- DeepSeek `reasoning_content` 和通用 Fake `provider_state`
- 确定性异常注入

Fake 没有 HTTP client，不读取应用 LLM 配置中的真实 API Key。

### 实际验证

```text
uv run pytest backend/tests/agent/providers -q
# 20 passed

uv run pytest backend/tests/agent/test_context.py -q
# 11 passed

uv run ruff check backend
# All checks passed

uv run mypy backend/app
# Success: no issues found in 44 source files

uv run mypy backend/tests/fakes/llm.py backend/tests/agent/providers backend/tests/agent/test_context.py
# Success: no issues found in 6 source files

uv run pytest backend/tests -q
# 103 passed, 9 failed
```

全量 9 个失败都位于并行开发中的 `backend/tests/integration/db/**`，共同原因为 P03
暂态把 PostgreSQL `record_status` enum 发送成 `"NORMAL"`，数据库只接受
`"normal"`；与 P06 Provider/Context 路径无关。主 Agent 将在 P03 稳定后统一复跑并在
P06 单独提交前补齐全量通过证据。

测试使用 `.invalid` Base URL、全局 HTTP send fail-fast monkeypatch 和纯内存 Fake；
没有调用真实 LLM、没有发起外网请求。

主 Agent 验收时补充了以下边界：

- 同一 assistant Tool Call 组内的 Tool Message 必须保持 `tool_calls[]` 原始顺序，且
  `request_message_id` 必须与 assistant 一致。
- Profile 的 `unsupported_optional_parameters` 在最终 request payload 边界执行，禁止
  DeepSeek/custom 的 `parallel_tool_calls`/`strict` 和 Qwen 的
  `enable_thinking` 等不兼容选项静默透传。
- 只有仍包含 Tool Call、确实要继续模型循环的 DeepSeek assistant 才恢复
  `reasoning_content`；final assistant 的过期 continuation state 被丢弃。
- `build_context` 与 `ContextBuildError` 已从 `backend.app.agent` 包级导出；内部模块使用
  具体 contracts/models import 避免循环依赖。

补强后 Provider 20 项、Context 11 项，共 31 项 targeted；P06 scoped Ruff 与 strict
mypy 继续通过。
