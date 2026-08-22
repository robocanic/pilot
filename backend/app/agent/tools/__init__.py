"""Public Tool-system surface for Agent assembly and middleware."""

from backend.app.agent.tools.base import (
    ToolBatchAbortedError,
    ToolBatchError,
    ToolBatchErrorCode,
    ToolBatchRegistrationError,
    ToolDefinition,
    ToolErrorCode,
    ToolOutput,
    ToolRegistrationError,
)
from backend.app.agent.tools.executor import ToolExecutor
from backend.app.agent.tools.ordered import OrderedToolBatch, OrderedToolCoordinator
from backend.app.agent.tools.parallel import ParallelToolBatch, ParallelToolCoordinator
from backend.app.agent.tools.registry import ToolRegistry
from backend.app.agent.tools.web_fetch import (
    WebFetchArguments,
    create_web_fetch_tool,
    resolve_host_addresses,
)

__all__ = [
    "OrderedToolBatch",
    "OrderedToolCoordinator",
    "ParallelToolBatch",
    "ParallelToolCoordinator",
    "ToolBatchAbortedError",
    "ToolBatchError",
    "ToolBatchErrorCode",
    "ToolBatchRegistrationError",
    "ToolDefinition",
    "ToolErrorCode",
    "ToolExecutor",
    "ToolOutput",
    "ToolRegistrationError",
    "ToolRegistry",
    "WebFetchArguments",
    "create_web_fetch_tool",
    "resolve_host_addresses",
]
