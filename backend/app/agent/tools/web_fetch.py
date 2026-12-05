"""Allowlisted, bounded, no-auth HTTP GET Tool with SSRF IP pinning."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import override

import certifi
import httpcore
import httpx
from backend.app.agent.models import AgentExecutionContext
from backend.app.agent.tools.base import ToolDefinition, ToolOutput
from backend.app.common.config import normalize_hostname
from pydantic import BaseModel, ConfigDict, Field

type HostResolver = Callable[[str, int], Awaitable[Sequence[str]]]
type AsyncTransportFactory = Callable[[], httpx.AsyncBaseTransport]
type SocketOption = (
    tuple[int, int, int]
    | tuple[int, int, bytes | bytearray]
    | tuple[int, int, None, int]
)

_USER_AGENT = "Mera-WebFetch/1.0"
_ACCEPT = "text/*, application/json, application/*+json, application/xml, application/*+xml"
_ERROR_MESSAGES = {
    "invalid_url": "The requested URL is invalid.",
    "target_not_allowed": "The requested URL is not allowed.",
    "target_not_public": "The requested URL is not publicly reachable.",
    "redirect_not_followed": "The response redirected to another URL.",
    "unsupported_content_type": "The response is not a supported text resource.",
    "response_too_large": "The response exceeded the Web Fetch size limit.",
}


class WebFetchArguments(BaseModel):
    """Model-controlled Web Fetch arguments."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2_048)


class _WebFetchPolicyError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(_ERROR_MESSAGES[code])
        self.code = code


class _PinnedPublicNetworkBackend(httpcore.AsyncNetworkBackend):
    """Connect strictly to pre-validated public IPs to prevent DNS rebinding TOCTOU."""

    def __init__(self, pinned_ips: tuple[str, ...]) -> None:
        if not pinned_ips:
            raise ValueError("pinned_ips cannot be empty")
        self._pinned_ips = pinned_ips
        self._inner = httpcore.AnyIOBackend()

    @override
    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        del host
        last_error: Exception | None = None
        for pinned_ip in self._pinned_ips:
            try:
                return await self._inner.connect_tcp(
                    host=pinned_ip,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except Exception as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    @override
    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        del path, timeout, socket_options
        raise httpcore.ConnectError("Unix sockets are disabled for web_fetch")

    @override
    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _PinnedAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    """HTTP transport backed by a pre-built SSLContext and IP-pinned network backend."""

    def __init__(
        self,
        *,
        ssl_context: ssl.SSLContext,
        pinned_ips: tuple[str, ...],
    ) -> None:
        super().__init__(verify=ssl_context, trust_env=False)
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            http1=True,
            http2=False,
            network_backend=_PinnedPublicNetworkBackend(pinned_ips),
        )


async def resolve_host_addresses(host: str, port: int) -> Sequence[str]:
    """Resolve every IPv4/IPv6 address without blocking the event loop."""
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(
        host,
        port,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
    )
    return tuple(sorted({str(record[4][0]) for record in records}))


def create_web_fetch_tool(
    *,
    allowed_hosts: frozenset[str],
    allow_all_public_hosts: bool = False,
    request_timeout_seconds: float,
    max_response_bytes: int,
    host_resolver: HostResolver = resolve_host_addresses,
    transport_factory: AsyncTransportFactory | None = None,
) -> ToolDefinition:
    """Create one configured Web Fetch ToolDefinition."""
    if not allow_all_public_hosts and not allowed_hosts:
        raise ValueError("web_fetch allowed_hosts cannot be empty")
    if request_timeout_seconds <= 0:
        raise ValueError("web_fetch request timeout must be positive")
    if max_response_bytes <= 0:
        raise ValueError("web_fetch response limit must be positive")
    try:
        normalized_hosts = frozenset(normalize_hostname(host) for host in allowed_hosts)
    except UnicodeError as exc:
        raise ValueError("web_fetch allowed_hosts contains an invalid host") from exc

    # Build the CA trust store once at tool creation time instead of per async call.
    ssl_context = (
        ssl.create_default_context(cafile=certifi.where())
        if transport_factory is None
        else None
    )

    async def execute(
        arguments: BaseModel,
        context: AgentExecutionContext,
    ) -> ToolOutput:
        del context
        parsed = WebFetchArguments.model_validate(arguments)
        try:
            return await _fetch(
                parsed.url,
                allowed_hosts=normalized_hosts,
                allow_all_public_hosts=allow_all_public_hosts,
                max_response_bytes=max_response_bytes,
                host_resolver=host_resolver,
                transport_factory=transport_factory,
                ssl_context=ssl_context,
                request_timeout_seconds=request_timeout_seconds,
            )
        except _WebFetchPolicyError as exc:
            return _policy_failure(exc.code)
        except httpx.TimeoutException as exc:
            raise TimeoutError from exc

    return ToolDefinition(
        name="web_fetch",
        description=(
            "Fetch one permitted public HTTP(S) text resource with a GET request. "
            "Redirects, authenticated requests, custom headers, and binary downloads "
            "are not supported."
        ),
        args_schema=WebFetchArguments,
        handler=execute,
        timeout_seconds=request_timeout_seconds,
        max_output_bytes=max_response_bytes + 4_096,
        has_side_effects=False,
    )


async def _fetch(
    raw_url: str,
    *,
    allowed_hosts: frozenset[str],
    allow_all_public_hosts: bool,
    max_response_bytes: int,
    host_resolver: HostResolver,
    transport_factory: AsyncTransportFactory | None,
    ssl_context: ssl.SSLContext | None,
    request_timeout_seconds: float,
) -> ToolOutput:
    url, host, port = _parse_target(
        raw_url,
        allowed_hosts,
        allow_all_public_hosts=allow_all_public_hosts,
    )
    addresses = await _resolve_target(host, port, host_resolver)
    if not addresses or any(not address.is_global for address in addresses):
        raise _WebFetchPolicyError("target_not_public")

    if transport_factory is not None:
        transport = transport_factory()
    else:
        assert ssl_context is not None
        transport = _PinnedAsyncHTTPTransport(
            ssl_context=ssl_context,
            pinned_ips=tuple(str(address) for address in addresses),
        )
    async with httpx.AsyncClient(
        transport=transport,
        timeout=httpx.Timeout(request_timeout_seconds),
        follow_redirects=False,
        trust_env=False,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": _ACCEPT,
            "Accept-Encoding": "identity",
        },
    ) as client:
        async with client.stream("GET", url) as response:
            if 300 <= response.status_code < 400:
                return _policy_failure("redirect_not_followed")

            media_type = _media_type(response)
            if not _is_supported_media_type(media_type):
                return _policy_failure("unsupported_content_type")
            if _declared_too_large(response, max_response_bytes):
                return _policy_failure("response_too_large")

            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > max_response_bytes:
                    return _policy_failure("response_too_large")
                body.extend(chunk)

            return ToolOutput(
                root={
                    "ok": True,
                    "url": str(url),
                    "status_code": response.status_code,
                    "media_type": media_type,
                    "content": _decode_body(body, response.encoding),
                }
            )


def _parse_target(
    raw_url: str,
    allowed_hosts: frozenset[str],
    *,
    allow_all_public_hosts: bool,
) -> tuple[httpx.URL, str, int]:
    try:
        url = httpx.URL(raw_url)
    except (httpx.InvalidURL, UnicodeError) as exc:
        raise _WebFetchPolicyError("invalid_url") from exc
    if url.scheme not in {"http", "https"} or not url.host:
        raise _WebFetchPolicyError("invalid_url")
    if url.userinfo or url.fragment:
        raise _WebFetchPolicyError("invalid_url")

    try:
        host = normalize_hostname(url.host)
    except UnicodeError as exc:
        raise _WebFetchPolicyError("invalid_url") from exc
    if not allow_all_public_hosts and host not in allowed_hosts:
        raise _WebFetchPolicyError("target_not_allowed")
    expected_port = 80 if url.scheme == "http" else 443
    if url.port not in {None, expected_port}:
        raise _WebFetchPolicyError("target_not_allowed")
    return url, host, expected_port


async def _resolve_target(
    host: str,
    port: int,
    host_resolver: HostResolver,
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        raw_addresses = await host_resolver(host, port)
    else:
        return (literal,)

    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for raw_address in raw_addresses:
        try:
            addresses.append(ipaddress.ip_address(raw_address))
        except ValueError as exc:
            raise _WebFetchPolicyError("target_not_public") from exc
    return tuple(addresses)


def _media_type(response: httpx.Response) -> str:
    content_type = str(response.headers.get("content-type", ""))
    return content_type.split(";", maxsplit=1)[0].strip().lower()


def _is_supported_media_type(media_type: str) -> bool:
    return (
        media_type.startswith("text/")
        or media_type in {"application/json", "application/xml"}
        or media_type.endswith("+json")
        or media_type.endswith("+xml")
    )


def _declared_too_large(response: httpx.Response, max_response_bytes: int) -> bool:
    value = response.headers.get("content-length")
    if value is None:
        return False
    try:
        return int(value) > max_response_bytes
    except ValueError:
        return False


def _decode_body(body: bytearray, encoding: str | None) -> str:
    selected = encoding or "utf-8"
    try:
        return body.decode(selected, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def _policy_failure(code: str) -> ToolOutput:
    return ToolOutput(
        root={
            "ok": False,
            "error": {
                "code": code,
                "message": _ERROR_MESSAGES[code],
            },
        }
    )
