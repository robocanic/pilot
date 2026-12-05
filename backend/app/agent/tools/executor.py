"""Provider-neutral Tool argument validation and execution."""

import asyncio
import json
import logging
import re
from collections.abc import Mapping

from backend.app.agent.contracts import BaseToolExecutor
from backend.app.agent.models import ToolExecutionResult, ToolInvocation
from backend.app.agent.tools.base import (
    RESERVED_CONTEXT_FIELDS,
    ToolDefinition,
    ToolErrorCode,
    ToolOutput,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

_LOGGER = logging.getLogger(__name__)
_ARGUMENTS_ADAPTER = TypeAdapter(dict[str, JsonValue])
_ERROR_MESSAGE = {
    ToolErrorCode.NOT_FOUND: "The requested tool is not available.",
    ToolErrorCode.INVALID_ARGUMENTS: "The tool arguments are invalid.",
    ToolErrorCode.TIMEOUT: "The tool did not finish within its time limit.",
    ToolErrorCode.OUTPUT_TOO_LARGE: "The tool result exceeded its size limit.",
    ToolErrorCode.EXECUTION_FAILED: "The tool could not complete the request.",
}
_SENSITIVE_VALUE = re.compile(
    r"(?i)(\b(?:api[_-]?key|authorization|password|secret|token)\b"
    r"\s*[:=]\s*)([\"']?)[^,\s}\"']+\2"
)
_BEARER_TOKEN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-=]+")
_OPENAI_STYLE_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_REDACTED = "[REDACTED]"
_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "password",
        "secret",
        "token",
    }
)
_SENSITIVE_KEY_SUFFIXES = (
    "_api_key",
    "_password",
    "_secret",
    "_token",
)


class ToolExecutor(BaseToolExecutor):
    """Execute only definitions held by one explicit Tool Registry."""

    def __init__(
        self,
        definitions: Mapping[str, ToolDefinition],
        *,
        default_timeout_seconds: float,
        default_max_output_bytes: int,
    ) -> None:
        if default_timeout_seconds <= 0:
            raise ValueError("default_timeout_seconds must be positive")
        if default_max_output_bytes <= 0:
            raise ValueError("default_max_output_bytes must be positive")
        self._definitions = definitions
        self._default_timeout_seconds = default_timeout_seconds
        self._default_max_output_bytes = default_max_output_bytes

    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        """Validate, run, redact, and bound one explicitly registered Tool."""
        definition = self._definitions.get(invocation.name)
        if definition is None:
            return _failure(ToolErrorCode.NOT_FOUND)

        try:
            raw_arguments = _ARGUMENTS_ADAPTER.validate_json(invocation.arguments)
        except ValidationError:
            return _failure(ToolErrorCode.INVALID_ARGUMENTS)

        if RESERVED_CONTEXT_FIELDS.intersection(raw_arguments):
            return _failure(ToolErrorCode.INVALID_ARGUMENTS)

        try:
            arguments = definition.args_schema.model_validate(raw_arguments)
        except ValidationError:
            return _failure(ToolErrorCode.INVALID_ARGUMENTS)

        timeout_seconds = definition.timeout_seconds or self._default_timeout_seconds
        try:
            async with asyncio.timeout(timeout_seconds):
                output = await definition.handler(arguments, invocation.context)
        except TimeoutError as exc:
            _LOGGER.warning(
                "Tool execution timed out",
                extra=_log_extra(
                    invocation,
                    error_code=ToolErrorCode.TIMEOUT,
                    exception=exc,
                ),
            )
            return _failure(ToolErrorCode.TIMEOUT)
        except Exception as exc:
            _LOGGER.error(
                "Tool execution failed",
                extra=_log_extra(
                    invocation,
                    error_code=ToolErrorCode.EXECUTION_FAILED,
                    exception=exc,
                ),
            )
            return _failure(ToolErrorCode.EXECUTION_FAILED)

        if not isinstance(output, ToolOutput):
            return _failure(ToolErrorCode.EXECUTION_FAILED)

        serialized = _serialize_output(ToolOutput(root=_redact_json(output.root)))
        max_output_bytes = definition.max_output_bytes or self._default_max_output_bytes
        if len(serialized.encode("utf-8")) > max_output_bytes:
            return _failure(ToolErrorCode.OUTPUT_TOO_LARGE)

        return ToolExecutionResult(success=True, content=serialized)


def _serialize_output(output: ToolOutput) -> str:
    if isinstance(output.root, str):
        return output.root
    return json.dumps(
        output.root,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _redact_sensitive_values(content: str) -> str:
    content = _BEARER_TOKEN.sub(f"Bearer {_REDACTED}", content)
    content = _SENSITIVE_VALUE.sub(rf"\1\2{_REDACTED}\2", content)
    return _OPENAI_STYLE_KEY.sub(_REDACTED, content)


def _redact_json(value: JsonValue) -> JsonValue:
    if isinstance(value, str):
        return _redact_sensitive_values(value)
    if isinstance(value, list):
        return [_redact_json(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (
                _REDACTED
                if _is_sensitive_key(key)
                else _redact_json(item)
            )
            for key, item in value.items()
        }
    return value


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return normalized in _SENSITIVE_KEYS or normalized.endswith(
        _SENSITIVE_KEY_SUFFIXES
    )


def _log_extra(
    invocation: ToolInvocation,
    *,
    error_code: ToolErrorCode,
    exception: Exception,
) -> dict[str, int | str]:
    return {
        "conversation_id": invocation.context.conversation_id,
        "turn_id": invocation.context.turn_id,
        "request_message_id": invocation.context.request_message_id,
        "tool_call_id": invocation.tool_call_id,
        "tool_name": invocation.name,
        "error_code": error_code.value,
        "exception_type": type(exception).__name__,
    }


def _failure(code: ToolErrorCode) -> ToolExecutionResult:
    content = json.dumps(
        {
            "error": {
                "code": code.value,
                "message": _ERROR_MESSAGE[code],
            }
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return ToolExecutionResult(
        success=False,
        content=content,
        error_code=code.value,
    )
