"""The sole Phase 1 LangChain Agent construction entry point."""

from collections.abc import Sequence

from langchain.agents import AgentState, create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import InputAgentState, OutputAgentState
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.graph.state import CompiledStateGraph

type AgentGraph = CompiledStateGraph[
    AgentState[None],
    None,
    InputAgentState,
    OutputAgentState[None],
]


class AgentFactory:
    """Compose a standard create_agent graph without persistence or transport setup."""

    def build(
        self,
        *,
        model: BaseChatModel,
        tools: Sequence[BaseTool],
        system_prompt: str,
        middleware: Sequence[AgentMiddleware[AgentState[None], None]],
    ) -> AgentGraph:
        return create_agent(
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            middleware=middleware,
        )
