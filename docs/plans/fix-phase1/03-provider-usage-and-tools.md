# fix-phase1 / Plan 03: Provider `stream_usage` & Tool Execution Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable profile-aware `stream_usage` (with config override) on the OpenAI-compatible provider adapter, reserve `turn_id` against model spoofing in Tool arguments, add redacted structured exception logging in `ToolExecutor`, and convert `ToolRegistry`'s bypassed LangChain closure into an explicit schema-only stub.

**Architecture:** Keep provider capability rules declarative in `profiles.py` (`resolve_stream_usage`) so `custom` gateways remain conservative by default while `openai`/`deepseek`/`qwen` enable `stream_options.include_usage`. Keep all Tool security guards centralized in `ToolDefinition` and `ToolExecutor`, and make the LangChain `StructuredTool` adapter fail loudly if ever invoked outside `ToolExecutionMiddleware`.

**Tech Stack:** Python 3.12, `langchain-openai`, Pydantic v2, Python `logging`, pytest, Ruff, mypy strict.

**Spec:** [docs/specs/fix-phase1/SPEC.md](../../specs/fix-phase1/SPEC.md) (v1.0, §2.3, §3 F4 & F7)

### 仓库计划元信息（麦芽（Mera） 协作约束）

- **状态**：`pending`
- **前置**：P01（契约冻结与公共模型）完成并交接。
- **并行性**：Wave 2，可与 P02、P06 并行执行。
- **独占路径**：
  - `backend/app/agent/providers/profiles.py`
  - `backend/app/agent/providers/openai_chat_completions.py`
  - `backend/app/agent/tools/base.py`
  - `backend/app/agent/tools/executor.py`
  - `backend/app/agent/tools/registry.py`
  - `backend/tests/agent/providers/**`
  - `backend/tests/agent/tools/**`
- **禁止项**：禁止访问真实 LLM 或外网；禁止在日志输出敏感参数原文、返回值或密钥；禁止修改 `backend/app/db/**`、`runner.py`、`middleware/**`、`services/**`、`api/**` 或 `frontend/**`。

## Global Constraints

- `supports_stream_usage`: `openai=True`, `deepseek=True`, `qwen=True`, `custom=False` (`SPEC.md` §2.3).
- `llm.stream_usage` explicit `True`/`False` overrides profile default; `None` falls back to `supports_stream_usage` (`SPEC.md` §2.3).
- `RESERVED_CONTEXT_FIELDS` must forbid `"user_id"`, `"conversation_id"`, `"request_message_id"`, and `"turn_id"`.
- Logs must NEVER contain secrets, API keys, `Authorization`, raw tool arguments, or raw tool outputs (`AGENTS.md` §3).

## Review Focus

- `custom` profile with `llm.stream_usage=True` override must pass `stream_usage=True` to `_ProfiledChatOpenAI` without tripping `unsupported_optional_parameters` (`stream_options` must be permitted when `stream_usage=True`).
- `openai` profile with `llm.stream_usage=False` override must keep `stream_usage=False`.
- `_DeepSeekChatOpenAI` handling a trailing usage-only chunk (`choices: []`, `usage: {...}`) without crashing `_read_reasoning_delta`.
- `ToolExecutor` logging an unexpected exception that contains `"Bearer sk-secret1234567890"` inside the exception message must NOT leak that secret into the log record (`exception_type` only, no raw `str(exc)`).
- Direct invocation of a `StructuredTool` returned by `ToolRegistry.snapshot(context)` outside `ToolExecutionMiddleware` raising explicit `RuntimeError`.

---

### Task 1: Profile `supports_stream_usage`, `resolve_stream_usage` & Provider Adapter Wiring

**Files:**
- Modify: `backend/app/agent/providers/profiles.py:19-91`
- Modify: `backend/app/agent/providers/openai_chat_completions.py:38-168`
- Modify: `backend/app/agent/providers/__init__.py`
- Test: `backend/tests/agent/providers/test_profiles.py`
- Test: `backend/tests/agent/providers/test_openai_chat_completions.py`

**Interfaces:**
- Consumes: `ProviderProfileCapabilities.supports_stream_usage: bool`, `ProviderConfig.stream_usage: bool` (from P01)
- Produces:
  - `resolve_stream_usage(profile: CompatibilityProfile, override: bool | None) -> bool` (exported from `backend.app.agent.providers`)

- [ ] **Step 1: Write the failing provider capability & adapter tests**

Add to `backend/tests/agent/providers/test_profiles.py` and `test_openai_chat_completions.py`:
```python
def test_resolve_stream_usage_respects_profile_defaults_and_overrides() -> None:
    assert resolve_stream_usage(CompatibilityProfile.OPENAI, None) is True
    assert resolve_stream_usage(CompatibilityProfile.DEEPSEEK, None) is True
    assert resolve_stream_usage(CompatibilityProfile.QWEN, None) is True
    assert resolve_stream_usage(CompatibilityProfile.CUSTOM, None) is False
    assert resolve_stream_usage(CompatibilityProfile.CUSTOM, True) is True
    assert resolve_stream_usage(CompatibilityProfile.OPENAI, False) is False

def test_adapter_passes_config_stream_usage_and_handles_empty_choices_usage_chunk() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)
    model = adapter.create_model(_provider_config(CompatibilityProfile.DEEPSEEK, stream_usage=True))
    assert getattr(model, "stream_usage") is True
    chunk = model._convert_chunk_to_generation_chunk(
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}},
        AIMessageChunk,
        None,
    )
    assert chunk is not None
    assert chunk.message.usage_metadata == {
        "input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/agent/providers -k "stream_usage or empty_choices" -v`
Expected: FAIL (`ImportError: resolve_stream_usage` / `stream_usage is False`).

- [ ] **Step 3: Implement `supports_stream_usage`, `resolve_stream_usage`, and `config.stream_usage` wiring**

Update `_PROFILE_CAPABILITIES` in `profiles.py`, add `resolve_stream_usage`, pass `"stream_usage": config.stream_usage` in `OpenAIChatCompletionsAdapter.create_model` (replacing hardcoded `False`), and ensure `_ProfiledChatOpenAI._get_request_payload` permits `stream_options` when `stream_usage=True`.

- [ ] **Step 4: Run provider tests to verify pass**

Run: `uv run pytest backend/tests/agent/providers -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/agent/providers backend/tests/agent/providers
git commit -m "feat(providers): support profile-default and overridable stream_usage"
```

---

### Task 2: Reserve `turn_id`, Add Redacted `ToolExecutor` Logs & Convert `ToolRegistry` Stub

**Files:**
- Modify: `backend/app/agent/tools/base.py:11-17`
- Modify: `backend/app/agent/tools/executor.py:1-106`
- Modify: `backend/app/agent/tools/registry.py:46-81`
- Test: `backend/tests/agent/tools/test_executor.py`
- Test: `backend/tests/agent/tools/test_registry.py`

**Interfaces:**
- Consumes: `AgentExecutionContext.turn_id` (from P01)
- Produces:
  - `RESERVED_CONTEXT_FIELDS` containing `{"user_id", "conversation_id", "request_message_id", "turn_id"}`
  - Redacted warning/error logs in `ToolExecutor.execute`
  - Schema-only `StructuredTool` stub in `ToolRegistry._as_langchain_tool` raising `RuntimeError("Tool must execute through ToolExecutionMiddleware.")` if called directly

- [ ] **Step 1: Write the failing tool security, logging & stub tests**

Add to `backend/tests/agent/tools/test_executor.py` and `test_registry.py`:
```python
def test_tool_definition_and_executor_reject_reserved_turn_id() -> None:
    class BadArgs(BaseModel):
        model_config = ConfigDict(extra="forbid")
        turn_id: int
    with pytest.raises(ValidationError):
        ToolDefinition(name="bad", description="bad", args_schema=BadArgs, handler=_noop)

async def test_tool_executor_logs_redacted_metadata_without_leaking_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def boom(args: BaseModel, ctx: AgentExecutionContext) -> ToolOutput:
        raise RuntimeError("Bearer sk-supersecret1234567890")
    # Execute via ToolExecutor and capture WARNING/ERROR logs
    with caplog.at_level(logging.WARNING, logger="backend.app.agent.tools.executor"):
        result = await executor.execute(invocation)
    assert result.error_code == ToolErrorCode.EXECUTION_FAILED.value
    assert len(caplog.records) == 1
    assert "sk-supersecret" not in caplog.text
    assert caplog.records[0].__dict__["tool_name"] == invocation.name
    assert caplog.records[0].__dict__["turn_id"] == invocation.context.turn_id
    assert caplog.records[0].__dict__["exception_type"] == "RuntimeError"

async def test_registry_snapshot_langchain_tool_is_schema_only_stub() -> None:
    lc_tool = registry.snapshot(context)[0]
    with pytest.raises(RuntimeError, match="ToolExecutionMiddleware"):
        await lc_tool.ainvoke({"value": 1})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest backend/tests/agent/tools -k "reserved_turn_id or logs_redacted or schema_only_stub" -v`
Expected: FAIL

- [ ] **Step 3: Implement `base.py`, `executor.py`, and `registry.py` changes**

1. Add `"turn_id"` to `RESERVED_CONTEXT_FIELDS` in `backend/app/agent/tools/base.py`.
2. Add `_LOGGER = logging.getLogger(__name__)` in `backend/app/agent/tools/executor.py`; log `warning` on `TimeoutError` and `error` on unexpected `Exception` with `extra={"conversation_id": ..., "turn_id": ..., "request_message_id": ..., "tool_call_id": ..., "tool_name": ..., "error_code": ..., "exception_type": type(exc).__name__}` (never pass `exc_info=True` with unsanitized secret text or `str(exc)`).
3. Replace the bypassed `invoke` body in `ToolRegistry._as_langchain_tool` with a schema-only stub raising `RuntimeError("Tool must execute through ToolExecutionMiddleware.")` and update existing `test_registry.py` assertions that previously invoked the LangChain wrapper directly to test via `registry.executor.execute(...)`.

- [ ] **Step 4: Run targeted tests, Ruff & mypy**

Run:
```bash
uv run pytest backend/tests/agent/providers backend/tests/agent/tools -q
uv run ruff check backend/app/agent/providers backend/app/agent/tools backend/tests/agent/providers backend/tests/agent/tools
uv run mypy backend/app/agent/providers backend/app/agent/tools
```
Expected: All PASS, 0 lint/type errors.

- [ ] **Step 5: Commit & Record Handoff**

```bash
git add backend/app/agent/tools backend/tests/agent/tools
git commit -m "feat(tools): reserve turn_id, log redacted failures, and make LC tool schema-only"
```

## 验收与交接

- 待 P03 完成后回填：实际验证命令结果与 `resolve_stream_usage` 导出路径，供 P04/P05 消费。
