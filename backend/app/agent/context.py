"""Strict persisted-message context construction."""

from collections.abc import Sequence

from backend.app.agent.contracts import BaseChatModelAdapter
from backend.app.agent.models import MessageRole, PersistedMessage
from langchain_core.messages import BaseMessage


class ContextBuildError(ValueError):
    """Stable failure for an inconsistent persisted conversation history."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _validate_order_and_ownership(
    messages: Sequence[PersistedMessage],
) -> None:
    if not messages:
        return
    first = messages[0]
    previous_sequence = 0
    for message in messages:
        if (
            message.user_id != first.user_id
            or message.conversation_id != first.conversation_id
        ):
            raise ContextBuildError(
                "mixed_conversation_context",
                "Context messages must belong to one user and conversation.",
            )
        if message.sequence_no <= previous_sequence:
            raise ContextBuildError(
                "invalid_message_sequence",
                "Context messages must have a strictly increasing sequence.",
            )
        previous_sequence = message.sequence_no


def _group_messages(
    messages: Sequence[PersistedMessage],
) -> tuple[tuple[PersistedMessage, ...], ...]:
    groups: list[tuple[PersistedMessage, ...]] = []
    index = 0
    while index < len(messages):
        message = messages[index]
        if message.role is MessageRole.TOOL:
            raise ContextBuildError(
                "dangling_tool_message",
                "A tool message has no preceding assistant tool call.",
            )
        if message.role is not MessageRole.ASSISTANT or not message.tool_calls:
            groups.append((message,))
            index += 1
            continue

        expected_ids = tuple(tool_call.id for tool_call in message.tool_calls)
        expected_id_set = set(expected_ids)
        if len(expected_id_set) != len(expected_ids):
            raise ContextBuildError(
                "duplicate_tool_call_id",
                "An assistant message contains duplicate tool call identifiers.",
            )
        group: list[PersistedMessage] = [message]
        observed_ids: list[str] = []
        observed_id_set: set[str] = set()
        index += 1
        while index < len(messages) and messages[index].role is MessageRole.TOOL:
            tool_message = messages[index]
            tool_call_id = tool_message.tool_call_id
            if tool_call_id not in expected_id_set or tool_call_id in observed_id_set:
                raise ContextBuildError(
                    "dangling_tool_message",
                    "A tool message does not match the active assistant tool calls.",
                )
            if tool_message.request_message_id != message.request_message_id:
                raise ContextBuildError(
                    "tool_request_mismatch",
                    "A tool message does not belong to the assistant request.",
                )
            if tool_message.turn_id != message.turn_id:
                raise ContextBuildError(
                    "tool_turn_mismatch",
                    "A tool message does not belong to the assistant turn.",
                )
            observed_ids.append(tool_call_id)
            observed_id_set.add(tool_call_id)
            group.append(tool_message)
            index += 1
        if observed_id_set != expected_id_set:
            raise ContextBuildError(
                "missing_tool_result",
                "An assistant tool call is missing its complete tool result.",
            )
        if tuple(observed_ids) != expected_ids:
            raise ContextBuildError(
                "tool_result_order_mismatch",
                "Tool messages must follow the assistant tool-call order.",
            )
        groups.append(tuple(group))
    return tuple(groups)


def _truncate_groups(
    groups: Sequence[tuple[PersistedMessage, ...]],
    message_limit: int,
) -> tuple[PersistedMessage, ...]:
    if message_limit < 1:
        raise ContextBuildError(
            "invalid_context_message_limit",
            "The context message limit must be positive.",
        )
    selected: list[tuple[PersistedMessage, ...]] = []
    remaining = message_limit
    for group in reversed(groups):
        if len(group) > remaining:
            break
        selected.append(group)
        remaining -= len(group)
    selected.reverse()
    return tuple(message for group in selected for message in group)


def build_context(
    messages: Sequence[PersistedMessage],
    *,
    adapter: BaseChatModelAdapter,
    message_limit: int,
) -> Sequence[BaseMessage]:
    """Validate, truncate by complete groups, and restore LangChain messages."""

    _validate_order_and_ownership(messages)
    groups = _group_messages(messages)
    selected = _truncate_groups(groups, message_limit)
    return tuple(adapter.restore_message(message) for message in selected)
