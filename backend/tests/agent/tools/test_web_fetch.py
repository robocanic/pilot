"""No-network Web Fetch Tool security, limits, wiring, and concurrency tests."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence

import httpx
import pytest
from backend.app.agent import AgentExecutionContext, ToolExecutionResult, ToolInvocation
from backend.app.agent.tools import (
    ParallelToolCoordinator,
    ToolErrorCode,
    ToolRegistry,
    create_web_fetch_tool,
)
from backend.app.common.config import Settings, WebFetchSettings
from backend.app.main import _build_default_agent_runtime
from pydantic import JsonValue, TypeAdapter

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_CONTEXT = AgentExecutionContext(user_id=1, conversation_id=2, request_message_id=3, turn_id=4)


async def public_resolver(host: str, port: int) -> Sequence[str]:
    assert host in {"example.com", "www.example.com"}
    assert port in {80, 443}
    return ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")


def invocation(url: str, *, tool_call_id: str = "call_fetch", index: int = 0) -> ToolInvocation:
    return ToolInvocation(
        tool_call_id=tool_call_id,
        name="web_fetch",
        arguments=json.dumps({"url": url}),
        index=index,
        context=_CONTEXT,
    )


def registry(
    handler: httpx.MockTransport,
    *,
    max_response_bytes: int = 1_024,
    resolver: Callable[[str, int], Awaitable[Sequence[str]]] = public_resolver,
    allowed_hosts: frozenset[str] = frozenset({"example.com", "www.example.com"}),
    allow_all_public_hosts: bool = False,
) -> ToolRegistry:
    tools = ToolRegistry(default_timeout_seconds=2, default_max_output_bytes=8_192)
    tools.register(
        create_web_fetch_tool(
            allowed_hosts=allowed_hosts,
            allow_all_public_hosts=allow_all_public_hosts,
            request_timeout_seconds=1,
            max_response_bytes=max_response_bytes,
            host_resolver=resolver,
            transport_factory=lambda: handler,
        )
    )
    return tools


def payload(result: ToolExecutionResult) -> dict[str, JsonValue]:
    return _JSON_OBJECT.validate_json(result.content)


@pytest.mark.asyncio
async def test_fetches_allowlisted_public_text_without_forwarding_credentials() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url == httpx.URL("https://example.com/page?q=pilot")
        assert request.headers["user-agent"] == "Pilot-WebFetch/1.0"
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        return httpx.Response(
            404,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text="not found",
        )

    tools = registry(httpx.MockTransport(respond))
    result = await tools.executor.execute(
        invocation("https://example.com/page?q=pilot")
    )

    assert result.success
    assert payload(result) == {
        "ok": True,
        "url": "https://example.com/page?q=pilot",
        "status_code": 404,
        "media_type": "text/html",
        "content": "not found",
    }


@pytest.mark.asyncio
async def test_matches_unicode_url_host_against_idna_allowlist() -> None:
    async def resolver(host: str, port: int) -> Sequence[str]:
        assert host == "xn--fsqu00a.xn--0zwm56d"
        assert port == 443
        return ("93.184.216.34",)

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("https://xn--fsqu00a.xn--0zwm56d/")
        return httpx.Response(
            200,
            headers={"Content-Type": "text/plain"},
            text="idna",
            request=request,
        )

    tools = registry(
        httpx.MockTransport(respond),
        resolver=resolver,
        allowed_hosts=frozenset({"xn--fsqu00a.xn--0zwm56d"}),
    )
    result = await tools.executor.execute(invocation("https://例子.测试/"))

    assert result.success
    assert payload(result)["content"] == "idna"


@pytest.mark.asyncio
async def test_allow_all_mode_accepts_an_unlisted_public_host() -> None:
    async def resolver(host: str, port: int) -> Sequence[str]:
        assert host == "public.example"
        assert port == 443
        return ("8.8.8.8",)

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"Content-Type": "text/plain"},
            text="public",
            request=request,
        )
    )
    tools = registry(
        transport,
        resolver=resolver,
        allowed_hosts=frozenset(),
        allow_all_public_hosts=True,
    )

    result = await tools.executor.execute(invocation("https://public.example/"))

    assert result.success
    assert payload(result)["content"] == "public"


@pytest.mark.asyncio
async def test_allow_all_mode_still_rejects_a_private_dns_result() -> None:
    async def resolver(host: str, port: int) -> Sequence[str]:
        assert host == "internal.example"
        assert port == 443
        return ("127.0.0.1",)

    tools = registry(
        httpx.MockTransport(
            lambda request: pytest.fail(f"unexpected request: {request.url}")
        ),
        resolver=resolver,
        allowed_hosts=frozenset(),
        allow_all_public_hosts=True,
    )

    result = await tools.executor.execute(invocation("https://internal.example/"))

    error = payload(result)["error"]
    assert isinstance(error, dict)
    assert error["code"] == "target_not_public"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "expected_code"),
    [
        ("file:///etc/passwd", "invalid_url"),
        ("https://user:secret@example.com/", "invalid_url"),
        ("https://example.com/#fragment", "invalid_url"),
        ("https://not-allowed.example/", "target_not_allowed"),
        ("https://example.com:8443/", "target_not_allowed"),
    ],
)
async def test_rejects_unsafe_targets_before_transport(
    url: str,
    expected_code: str,
) -> None:
    calls = 0

    def reject_transport(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise AssertionError(f"unexpected request: {request.url}")

    tools = registry(httpx.MockTransport(reject_transport))
    result = await tools.executor.execute(invocation(url))

    assert result.success
    assert payload(result)["ok"] is False
    error = payload(result)["error"]
    assert isinstance(error, dict)
    assert error["code"] == expected_code
    assert calls == 0


@pytest.mark.asyncio
async def test_rejects_host_when_any_dns_result_is_not_global() -> None:
    async def mixed_resolver(host: str, port: int) -> Sequence[str]:
        del host, port
        return ("93.184.216.34", "127.0.0.1")

    tools = registry(
        httpx.MockTransport(lambda request: httpx.Response(200, request=request)),
        resolver=mixed_resolver,
    )
    result = await tools.executor.execute(invocation("https://example.com/"))

    error = payload(result)["error"]
    assert isinstance(error, dict)
    assert error["code"] == "target_not_public"


@pytest.mark.asyncio
async def test_does_not_follow_redirects() -> None:
    calls = 0

    def redirect(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1/private"},
            request=request,
        )

    tools = registry(httpx.MockTransport(redirect))
    result = await tools.executor.execute(invocation("https://example.com/redirect"))

    error = payload(result)["error"]
    assert isinstance(error, dict)
    assert error["code"] == "redirect_not_followed"
    assert calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("headers", "content", "expected_code"),
    [
        ({"Content-Type": "image/png"}, b"image", "unsupported_content_type"),
        (
            {"Content-Type": "text/plain", "Content-Length": "100"},
            b"small",
            "response_too_large",
        ),
        ({"Content-Type": "text/plain"}, b"too-large", "response_too_large"),
    ],
)
async def test_rejects_unsupported_or_oversized_responses(
    headers: dict[str, str],
    content: bytes,
    expected_code: str,
) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers=headers, content=content, request=request)
    )
    tools = registry(transport, max_response_bytes=5)
    result = await tools.executor.execute(invocation("https://example.com/data"))

    error = payload(result)["error"]
    assert isinstance(error, dict)
    assert error["code"] == expected_code


@pytest.mark.asyncio
async def test_maps_http_timeout_and_network_failure_to_executor_errors() -> None:
    async def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("private timeout detail", request=request)

    async def network_failure(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("private network detail", request=request)

    timed_out = await registry(httpx.MockTransport(timeout)).executor.execute(
        invocation("https://example.com/timeout")
    )
    failed = await registry(httpx.MockTransport(network_failure)).executor.execute(
        invocation("https://example.com/failure")
    )

    assert timed_out.error_code == ToolErrorCode.TIMEOUT
    assert failed.error_code == ToolErrorCode.EXECUTION_FAILED
    assert "private" not in timed_out.content
    assert "private" not in failed.content


@pytest.mark.asyncio
async def test_two_web_fetch_handlers_overlap_but_commit_by_index() -> None:
    slow_started = asyncio.Event()
    fast_completed = asyncio.Event()
    release_slow = asyncio.Event()

    async def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow":
            slow_started.set()
            await release_slow.wait()
        else:
            fast_completed.set()
        return httpx.Response(
            200,
            headers={"Content-Type": "text/plain"},
            text=request.url.path,
            request=request,
        )

    tools = registry(httpx.MockTransport(respond))
    slow = invocation("https://example.com/slow", tool_call_id="call_slow", index=0)
    fast = invocation("https://example.com/fast", tool_call_id="call_fast", index=1)
    batch = ParallelToolCoordinator().register_batch((slow, fast))
    committed: list[str] = []

    def on_start(current: ToolInvocation) -> None:
        del current

    async def commit(
        current: ToolInvocation,
        result: ToolExecutionResult,
    ) -> None:
        assert result.success
        committed.append(current.tool_call_id)

    slow_task = asyncio.create_task(
        batch.execute(
            slow,
            tools.executor,
            on_start=on_start,
            commit_result=commit,
        )
    )
    await slow_started.wait()
    fast_task = asyncio.create_task(
        batch.execute(
            fast,
            tools.executor,
            on_start=on_start,
            commit_result=commit,
        )
    )
    await fast_completed.wait()

    assert committed == []
    release_slow.set()
    await asyncio.gather(slow_task, fast_task)
    assert committed == ["call_slow", "call_fast"]


def test_default_runtime_registers_web_fetch_only_when_enabled(settings: Settings) -> None:
    disabled_runtime = _build_default_agent_runtime(settings)
    disabled_names = [tool.name for tool in disabled_runtime.tool_registry.snapshot(_CONTEXT)]

    enabled_tools = settings.agent.tools.model_copy(
        update={
            "web_fetch": WebFetchSettings(
                enabled=True,
                allowed_hosts=frozenset({"example.com"}),
            )
        }
    )
    enabled_agent = settings.agent.model_copy(update={"tools": enabled_tools})
    enabled_settings = settings.model_copy(update={"agent": enabled_agent})
    enabled_runtime = _build_default_agent_runtime(enabled_settings)
    enabled_names = [tool.name for tool in enabled_runtime.tool_registry.snapshot(_CONTEXT)]

    assert "web_fetch" not in disabled_names
    assert enabled_names == ["web_fetch"]
