"""Disabled production launcher behavior."""

import pytest
from backend.app.agent import AgentExecutionContext, AgentLoopLaunchRequest
from backend.app.services.agent_loop_launcher import (
    AgentLoopUnavailableError,
    DisabledAgentLoopLauncher,
)


def test_disabled_launcher_fails_closed() -> None:
    launcher = DisabledAgentLoopLauncher()
    request = AgentLoopLaunchRequest(
        context=AgentExecutionContext(
            user_id=1,
            conversation_id=2,
            request_message_id=3,
            turn_id=4,
        )
    )

    with pytest.raises(AgentLoopUnavailableError):
        launcher.start(request)
