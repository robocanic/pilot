"""Agent loop launch implementations available at the HTTP boundary."""

from backend.app.agent import AgentLoopLaunchRequest, BaseAgentLoopLauncher


class AgentLoopUnavailableError(RuntimeError):
    """No runtime Agent launcher is installed."""


class DisabledAgentLoopLauncher(BaseAgentLoopLauncher):
    """Fail closed until P11 installs the process TaskRegistry launcher."""

    def start(self, request: AgentLoopLaunchRequest) -> None:
        del request
        raise AgentLoopUnavailableError("agent loop launcher is not configured")
