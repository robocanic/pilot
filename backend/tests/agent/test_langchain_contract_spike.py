"""Executable compatibility spike for the locked LangChain/LangGraph versions."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from importlib.metadata import version

import pytest
from backend.tests.agent.fixtures.contract_trace import (
    DEFAULT_PARALLEL_SIDE_EFFECT_TRACE,
    ORDERED_SIDE_EFFECT_TRACE,
    STREAM_MODES,
)
from langchain.agents import AgentState, create_agent
from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool, tool
from langgraph.config import get_stream_writer
from langgraph.runtime import Runtime
from langgraph.types import Command


class ScriptedStreamingChatModel(BaseChatModel):
    """Two-call model: two Tool Calls, then one final streamed answer."""

    call_count: int = 0
    fail_on_call: int | None = None

    @property
    def _llm_type(self) -> str:
        return "plan02-scripted-streaming"

    def bind_tools(
        self,
        tools: Sequence[object],
        *,
        tool_choice: str | None = None,
        **kwargs: object,
    ) -> Runnable[object, object]:
        del tools, tool_choice, kwargs
        return self

    def _generate(
        self,
        messages: list[object],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        del messages, stop, run_manager, kwargs
        raise AssertionError("the asynchronous agent must not use the synchronous model path")

    async def _agenerate(
        self,
        messages: list[object],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        del messages, stop, run_manager, kwargs
        invocation = self.call_count
        self.call_count += 1
        if invocation == self.fail_on_call:
            raise RuntimeError("scripted model failure")
        if invocation == 0:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            id="lc_model_call_1",
                            response_metadata={"finish_reason": "tool_calls"},
                            tool_calls=[
                                {
                                    "name": "slow_tool",
                                    "args": {"value": 1},
                                    "id": "call_slow",
                                    "type": "tool_call",
                                },
                                {
                                    "name": "fast_tool",
                                    "args": {"value": 2},
                                    "id": "call_fast",
                                    "type": "tool_call",
                                },
                            ],
                        )
                    )
                ]
            )
        if invocation == 1:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="all done",
                            id="lc_model_call_2",
                            response_metadata={"finish_reason": "stop"},
                        )
                    )
                ]
            )
        raise AssertionError("create_agent made an unexpected third model call")

    async def _astream(
        self,
        messages: list[object],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        del messages, stop, run_manager, kwargs
        invocation = self.call_count
        self.call_count += 1
        if invocation == self.fail_on_call:
            raise RuntimeError("scripted model failure")
        if invocation == 0:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    id="lc_model_call_1",
                    tool_call_chunks=[
                        {
                            "name": "slow_tool",
                            "args": '{"value":1}',
                            "id": "call_slow",
                            "index": 0,
                            "type": "tool_call_chunk",
                        }
                    ],
                )
            )
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    id="lc_model_call_1",
                    response_metadata={"finish_reason": "tool_calls"},
                    tool_call_chunks=[
                        {
                            "name": "fast_tool",
                            "args": '{"value":2}',
                            "id": "call_fast",
                            "index": 1,
                            "type": "tool_call_chunk",
                        }
                    ],
                )
            )
            return
        if invocation == 1:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="all ", id="lc_model_call_2")
            )
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="done",
                    id="lc_model_call_2",
                    response_metadata={"finish_reason": "stop"},
                )
            )
            return
        raise AssertionError("create_agent made an unexpected third model call")


class OrderedCoordinator:
    """Test-only proof that concurrent ToolNode tasks can serialize by index."""

    def __init__(self) -> None:
        self._next_index = 0
        self._condition = asyncio.Condition()

    async def run(
        self,
        index: int,
        operation: Callable[[], Awaitable[ToolMessage | Command[object]]],
    ) -> ToolMessage | Command[object]:
        async with self._condition:
            await self._condition.wait_for(lambda: index == self._next_index)
        try:
            return await operation()
        finally:
            async with self._condition:
                self._next_index += 1
                self._condition.notify_all()


class TraceMiddleware(AgentMiddleware[AgentState[None], None]):
    def __init__(
        self,
        trace: list[str],
        indices: dict[str, int],
        coordinator: OrderedCoordinator | None = None,
    ) -> None:
        self._trace = trace
        self._indices = indices
        self._coordinator = coordinator
        self.assistant_message_ids: list[str] = []

    async def abefore_agent(
        self,
        state: AgentState[None],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        del state, runtime
        self._trace.append("before_agent")
        return None

    async def abefore_model(
        self,
        state: AgentState[None],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        del runtime
        self._trace.append("before_model")
        if any(isinstance(message, ToolMessage) for message in state["messages"]):
            assert "tool:call_slow:persisted" in self._trace
            assert "tool:call_fast:persisted" in self._trace
        return None

    async def aafter_model(
        self,
        state: AgentState[None],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        del runtime
        message = state["messages"][-1]
        assert isinstance(message.id, str)
        self.assistant_message_ids.append(message.id)
        self._trace.append("after_model")
        self._trace.append(f"assistant:{message.id}:persisted")
        get_stream_writer()(
            {
                "kind": "assistant_persisted",
                "message_id": message.id,
            }
        )
        return None

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[
            [ToolCallRequest],
            Awaitable[ToolMessage | Command[object]],
        ],
    ) -> ToolMessage | Command[object]:
        tool_call_id = request.tool_call["id"]
        assert len(self.assistant_message_ids) == 1
        assert f"assistant:{self.assistant_message_ids[0]}:persisted" in self._trace

        async def execute_and_record() -> ToolMessage | Command[object]:
            result = await handler(request)
            self._trace.append(f"tool:{tool_call_id}:persisted")
            get_stream_writer()(
                {
                    "kind": "tool_persisted",
                    "tool_call_id": tool_call_id,
                }
            )
            return result

        if self._coordinator is None:
            return await execute_and_record()
        return await self._coordinator.run(
            self._indices[tool_call_id],
            execute_and_record,
        )

    async def aafter_agent(
        self,
        state: AgentState[None],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        del state, runtime
        self._trace.append("after_agent")
        return None


def make_tools(
    side_effect_trace: list[str],
    slow_started: asyncio.Event,
    fast_started: asyncio.Event,
    allow_slow_finish: asyncio.Event | None,
) -> tuple[BaseTool, BaseTool]:
    @tool
    async def slow_tool(value: int) -> str:
        """Return the first harmless scripted value."""
        side_effect_trace.append("slow:start")
        slow_started.set()
        if allow_slow_finish is None:
            await fast_started.wait()
        else:
            await allow_slow_finish.wait()
        side_effect_trace.append("slow:end")
        return str(value)

    @tool
    async def fast_tool(value: int) -> str:
        """Return the second harmless scripted value."""
        side_effect_trace.append("fast:start")
        fast_started.set()
        side_effect_trace.append("fast:end")
        return str(value)

    return slow_tool, fast_tool


@pytest.mark.asyncio
async def test_locked_versions_and_default_toolnode_parallelism() -> None:
    assert version("langchain") == "1.3.14"
    assert version("langgraph") == "1.2.9"
    assert version("langchain-openai") == "1.4.1"

    side_effect_trace: list[str] = []
    slow_started = asyncio.Event()
    fast_started = asyncio.Event()
    tools = make_tools(side_effect_trace, slow_started, fast_started, None)
    agent = create_agent(model=ScriptedStreamingChatModel(), tools=tools)

    result = await agent.ainvoke({"messages": [HumanMessage(content="run tools")]})

    assert result["messages"][-1].content == "all done"
    assert tuple(side_effect_trace) == DEFAULT_PARALLEL_SIDE_EFFECT_TRACE


@pytest.mark.asyncio
async def test_multimode_stream_middleware_custom_events_and_ordered_tools() -> None:
    lifecycle_trace: list[str] = []
    side_effect_trace: list[str] = []
    slow_started = asyncio.Event()
    fast_started = asyncio.Event()
    allow_slow_finish = asyncio.Event()
    tools = make_tools(
        side_effect_trace,
        slow_started,
        fast_started,
        allow_slow_finish,
    )
    middleware = TraceMiddleware(
        lifecycle_trace,
        {"call_slow": 0, "call_fast": 1},
        OrderedCoordinator(),
    )
    agent = create_agent(
        model=ScriptedStreamingChatModel(),
        tools=tools,
        middleware=[middleware],
    )
    observed: list[tuple[str, object]] = []

    async def collect() -> None:
        async for item in agent.astream(
            {"messages": [HumanMessage(content="run tools")]},
            stream_mode=list(STREAM_MODES),
            version="v2",
        ):
            assert isinstance(item, dict)
            mode = item["type"]
            payload = item["data"]
            assert isinstance(mode, str)
            observed.append((mode, payload))

    collection_task = asyncio.create_task(collect())
    slow_started_task = asyncio.create_task(slow_started.wait())
    completed, _ = await asyncio.wait(
        {collection_task, slow_started_task},
        return_when=asyncio.FIRST_COMPLETED,
    )
    if collection_task in completed:
        await collection_task
        raise AssertionError("the streamed Agent completed before the first Tool started")
    await slow_started_task
    assert not fast_started.is_set()
    allow_slow_finish.set()
    await collection_task

    assert tuple(side_effect_trace) == ORDERED_SIDE_EFFECT_TRACE
    assert set(mode for mode, _ in observed) == set(STREAM_MODES)
    custom_payloads = [payload for mode, payload in observed if mode == "custom"]
    streamed_message_ids: set[str] = set()
    terminal_chunk_ids: set[str] = set()
    for payload in (payload for mode, payload in observed if mode == "messages"):
        assert isinstance(payload, tuple)
        chunk, metadata = payload
        assert isinstance(metadata, dict)
        if isinstance(chunk, AIMessageChunk):
            assert metadata["langgraph_node"] == "model"
            assert chunk.id is not None
            streamed_message_ids.add(chunk.id)
            if chunk.chunk_position == "last":
                terminal_chunk_ids.add(chunk.id)
        else:
            assert isinstance(chunk, ToolMessage)
            assert metadata["langgraph_node"] == "tools"
    assert len(middleware.assistant_message_ids) == 2
    assert set(middleware.assistant_message_ids) < streamed_message_ids
    assert terminal_chunk_ids == set(middleware.assistant_message_ids)
    assert custom_payloads == [
        {
            "kind": "assistant_persisted",
            "message_id": middleware.assistant_message_ids[0],
        },
        {"kind": "tool_persisted", "tool_call_id": "call_slow"},
        {"kind": "tool_persisted", "tool_call_id": "call_fast"},
        {
            "kind": "assistant_persisted",
            "message_id": middleware.assistant_message_ids[1],
        },
    ]
    assert lifecycle_trace.index(
        f"assistant:{middleware.assistant_message_ids[0]}:persisted"
    ) < lifecycle_trace.index("tool:call_slow:persisted")
    assert lifecycle_trace.index("tool:call_fast:persisted") < lifecycle_trace.index(
        f"assistant:{middleware.assistant_message_ids[1]}:persisted"
    )
    assert lifecycle_trace[0] == "before_agent"
    assert lifecycle_trace[-1] == "after_agent"


@pytest.mark.asyncio
async def test_scripted_streaming_model_can_inject_failure_without_network() -> None:
    agent = create_agent(
        model=ScriptedStreamingChatModel(fail_on_call=0),
        tools=[],
    )

    with pytest.raises(RuntimeError, match="scripted model failure"):
        async for _ in agent.astream(
            {"messages": [HumanMessage(content="fail")]},
            stream_mode=list(STREAM_MODES),
            version="v2",
        ):
            pass
