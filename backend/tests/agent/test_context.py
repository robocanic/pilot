"""Strict context validation and complete-group truncation tests."""

import pytest
from backend.app.agent import (
    CompatibilityProfile,
    ContextBuildError,
    MessageRole,
    PersistedMessage,
    PersistedToolCall,
    ToolCallFunction,
    TurnUsage,
    build_context,
)
from backend.app.agent.middleware.message_persistence import (
    RepositoryMessagePersistence,
    extract_step_usage,
)
from backend.app.agent.providers import OpenAIChatCompletionsAdapter
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.ai import UsageMetadata
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ADAPTER = OpenAIChatCompletionsAdapter(CompatibilityProfile.CUSTOM)


def user(
    message_id: int,
    sequence_no: int,
    *,
    user_id: int = 1,
    conversation_id: int = 1,
) -> PersistedMessage:
    return PersistedMessage(
        id=message_id,
        user_id=user_id,
        conversation_id=conversation_id,
        sequence_no=sequence_no,
        role=MessageRole.USER,
        content=f"user-{message_id}",
    )


def assistant(
    message_id: int,
    sequence_no: int,
    *,
    tool_ids: tuple[str, ...] = (),
    turn_id: int = 1,
) -> PersistedMessage:
    return PersistedMessage(
        id=message_id,
        user_id=1,
        conversation_id=1,
        sequence_no=sequence_no,
        role=MessageRole.ASSISTANT,
        content=None if tool_ids else f"assistant-{message_id}",
        tool_calls=(
            tuple(
                PersistedToolCall(
                    id=tool_id,
                    function=ToolCallFunction(name="lookup", arguments="{}"),
                )
                for tool_id in tool_ids
            )
            or None
        ),
        request_message_id=1,
        turn_id=turn_id,
    )


def tool(
    message_id: int,
    sequence_no: int,
    tool_call_id: str,
    *,
    request_message_id: int = 1,
    turn_id: int = 1,
) -> PersistedMessage:
    return PersistedMessage(
        id=message_id,
        user_id=1,
        conversation_id=1,
        sequence_no=sequence_no,
        role=MessageRole.TOOL,
        content=f"tool-{message_id}",
        tool_call_id=tool_call_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
    )


def test_build_context_maps_roles_and_preserves_sequence() -> None:
    result = build_context(
        [
            user(1, 1),
            assistant(2, 2, tool_ids=("call_1",)),
            tool(3, 3, "call_1"),
            assistant(4, 4),
        ],
        adapter=ADAPTER,
        message_limit=10,
    )

    assert [type(message) for message in result] == [
        HumanMessage,
        AIMessage,
        ToolMessage,
        AIMessage,
    ]
    assert [message.id for message in result] == ["1", "2", "3", "4"]


@pytest.mark.parametrize(
    ("messages", "code"),
    [
        ([user(1, 2), user(2, 2)], "invalid_message_sequence"),
        ([user(1, 2), user(2, 1)], "invalid_message_sequence"),
        (
            [user(1, 1), user(2, 2, conversation_id=2)],
            "mixed_conversation_context",
        ),
        ([tool(2, 2, "call_1")], "dangling_tool_message"),
        (
            [assistant(2, 2, tool_ids=("call_1",))],
            "missing_tool_result",
        ),
        (
            [
                assistant(2, 2, tool_ids=("call_1",)),
                tool(3, 3, "call_other"),
            ],
            "dangling_tool_message",
        ),
        (
            [
                assistant(2, 2, tool_ids=("call_1",)),
                tool(3, 3, "call_1", request_message_id=99),
            ],
            "tool_request_mismatch",
        ),
        (
            [
                assistant(2, 2, tool_ids=("call_1",), turn_id=1),
                tool(3, 3, "call_1", turn_id=2),
            ],
            "tool_turn_mismatch",
        ),
        (
            [
                assistant(2, 2, tool_ids=("call_1", "call_2")),
                tool(3, 3, "call_2"),
                tool(4, 4, "call_1"),
            ],
            "tool_result_order_mismatch",
        ),
    ],
)
def test_build_context_rejects_inconsistent_history(
    messages: list[PersistedMessage],
    code: str,
) -> None:
    with pytest.raises(ContextBuildError) as caught:
        build_context(messages, adapter=ADAPTER, message_limit=10)

    assert caught.value.code == code


def test_context_limit_never_splits_assistant_tool_group() -> None:
    history = [
        user(1, 1),
        assistant(2, 2, tool_ids=("call_1", "call_2")),
        tool(3, 3, "call_1"),
        tool(4, 4, "call_2"),
        assistant(5, 5),
    ]

    result = build_context(
        history,
        adapter=ADAPTER,
        message_limit=3,
    )

    assert [message.id for message in result] == ["5"]


def test_oversized_latest_tool_group_is_dropped_whole() -> None:
    history = [
        user(1, 1),
        assistant(2, 2, tool_ids=("call_1", "call_2")),
        tool(3, 3, "call_1"),
        tool(4, 4, "call_2"),
    ]

    result = build_context(
        history,
        adapter=ADAPTER,
        message_limit=2,
    )

    assert result == ()


def test_extract_step_usage_returns_none_when_absent() -> None:
    message = AIMessage(content="hello")
    assert extract_step_usage(message) is None


def test_extract_step_usage_parses_valid_usage_metadata() -> None:
    message = AIMessage(
        content="hello",
        usage_metadata=UsageMetadata(
            input_tokens=12,
            output_tokens=8,
            total_tokens=20,
        ),
    )
    assert extract_step_usage(message) == TurnUsage(
        input_tokens=12,
        output_tokens=8,
        total_tokens=20,
    )


def test_extract_step_usage_accepts_zero_token_counts() -> None:
    message = AIMessage(
        content="hello",
        usage_metadata=UsageMetadata(
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
        ),
    )
    assert extract_step_usage(message) == TurnUsage(
        input_tokens=0,
        output_tokens=0,
        total_tokens=0,
    )


@pytest.mark.parametrize(
    "raw_usage",
    [
        {"input_tokens": -1, "output_tokens": 5, "total_tokens": 4},
        {"input_tokens": 10, "output_tokens": -2, "total_tokens": 8},
        {"input_tokens": 10, "output_tokens": 5, "total_tokens": -1},
        {"input_tokens": True, "output_tokens": 5, "total_tokens": 6},
        {"input_tokens": 10, "output_tokens": False, "total_tokens": 10},
        {"input_tokens": "10", "output_tokens": 5, "total_tokens": 15},
        {"input_tokens": 10},
    ],
)
def test_extract_step_usage_rejects_invalid_usage_metadata(
    raw_usage: dict[str, object],
) -> None:
    message = AIMessage(content="hello")
    object.__setattr__(message, "usage_metadata", raw_usage)
    assert extract_step_usage(message) is None


def test_extract_step_usage_computes_total_when_omitted() -> None:
    message = AIMessage(content="hello")
    object.__setattr__(message, "usage_metadata", {"input_tokens": 10, "output_tokens": 5})
    assert extract_step_usage(message) == TurnUsage(
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
    )


def test_repository_persistence_rejects_non_positive_context_message_limit() -> None:
    factory: async_sessionmaker[AsyncSession] = async_sessionmaker()
    with pytest.raises(ValueError, match="context_message_limit"):
        RepositoryMessagePersistence(factory, ADAPTER, context_message_limit=0)
