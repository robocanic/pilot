"""Deterministic regression tests for fix-phase1 v4.0 (F10) backend hardening."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import httpx
import pytest
from backend.app.agent import (
    AgentExecutionContext,
    AgentStatus,
    BaseConversationStreamAccess,
    OutboundAgentEvent,
    OutboundChatCompletion,
    OutboundDone,
    OutboundStreamEvent,
    TurnStatus,
    TurnStreamState,
)
from backend.app.agent.middleware import RepositoryMessagePersistence
from backend.app.agent.tools.web_fetch import (
    _PinnedPublicNetworkBackend,
    create_web_fetch_tool,
)
from backend.app.auth import (
    AuthServiceUnavailable,
    BoundedArgon2PasswordHasher,
    EmailNormalizer,
    PasswordPolicy,
    SessionCheckStatus,
    SessionToken,
)
from backend.app.auth.models import IssuedSession
from backend.app.auth.sessions import HmacTokenCodec, RedisSessionStore
from backend.app.common.config import AuthSettings, Settings
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateConversation,
    CreateTurn,
    CreateUserMessage,
    MessageRepository,
    Turn,
    TurnRepository,
    session_scope,
)
from backend.app.main import create_app
from backend.app.schemas.sse import (
    AgentEventEnvelope,
    AgentEventType,
    ChatCompletionChoice,
    ChatCompletionDelta,
    LoopCompletedData,
    LoopStartedData,
    OpenAIChatCompletionChunk,
)
from backend.app.services import (
    ConversationStreamingService,
    LoopRecoveryService,
    RedisAgentEventSink,
    RedisStreamId,
)
from backend.app.services.authentication import AuthenticationService
from backend.tests.fakes.auth import FakePasswordHasher, FakeSessionStore
from backend.tests.fakes.llm import FakeChatModelAdapter, ScriptedStreamingChatModel
from backend.tests.integration.db.conftest import (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)
from backend.tests.support.users import ensure_test_user
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import update

_DB_FIXTURES = (clean_business_tables, database_engine, database_url, session_factory)
pytestmark = pytest.mark.asyncio


async def test_multi_worker_lease_protects_live_turns_and_reaps_only_expired(
    session_factory: AsyncSessionFactory,
) -> None:
    async with session_scope(session_factory) as session:
        await ensure_test_user(session, user_id=1, display_name="Multi Worker User")
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        conv = await conversations.create_running_for_user(
            1,
            CreateConversation(title="Worker A Live Turn"),
        )
        user_msg = await messages.create_user(
            1,
            conv.id,
            CreateUserMessage(
                sequence_no=1,
                content="still working",
                client_message_id=uuid4(),
            ),
        )
        turn = await turns.create_running(
            1,
            conv.id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=user_msg.id,
                provider="openai",
                model="gpt-4o-mini",
                lease_owner="worker-a",
                lease_ttl_seconds=60.0,
            ),
        )

    persistence = RepositoryMessagePersistence(
        session_factory,
        FakeChatModelAdapter(ScriptedStreamingChatModel(script=())),
    )
    recovery = LoopRecoveryService(session_factory, persistence)

    # Worker B starts up while Worker A's lease is active: must NOT reap turn or mark conv failed.
    assert await recovery.recover_all_users() == 0

    async with session_scope(session_factory) as session:
        turns = TurnRepository(session)
        # Wrong worker cannot renew Worker A's lease; Worker A can renew it.
        assert not await turns.renew_lease(
            1,
            conv.id,
            turn.id,
            lease_owner="worker-b",
            lease_ttl_seconds=60.0,
        )
        assert await turns.renew_lease(
            1,
            conv.id,
            turn.id,
            lease_owner="worker-a",
            lease_ttl_seconds=60.0,
        )
        live_turn = await turns.get_normal_for_user(1, conv.id, turn.id)
        live_conv = await ConversationRepository(session).get_normal_for_user(1, conv.id)
    assert live_turn is not None and live_turn.turn_status is TurnStatus.RUNNING
    assert live_conv is not None and live_conv.agent_status is AgentStatus.RUNNING

    # Simulate Worker A crash -> lease expires -> Worker B reaps it cleanly.
    async with session_scope(session_factory) as session:
        await session.execute(
            update(Turn)
            .where(Turn.id == turn.id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )

    assert await recovery.recover_all_users() == 1
    assert await recovery.recover_all_users() == 0

    async with session_scope(session_factory) as session:
        reaped_turn = await TurnRepository(session).get_normal_for_user(1, conv.id, turn.id)
        reaped_conv = await ConversationRepository(session).get_normal_for_user(1, conv.id)
    assert reaped_turn is not None
    assert reaped_turn.turn_status is TurnStatus.FAILED
    assert reaped_turn.error_code == "server_restarted"
    assert reaped_turn.lease_owner is None
    assert reaped_turn.lease_expires_at is None
    assert reaped_conv is not None
    assert reaped_conv.agent_status is AgentStatus.FAILED


async def test_sse_drains_trailing_chunks_on_idle_to_completed_transition_and_throttles_auth(
    settings: Settings,
) -> None:
    redis = Redis.from_url(str(settings.redis.url), decode_responses=True)
    conversation_id = 9_101
    turn_id = 9_202
    key = f"conversation:{conversation_id}:turn:{turn_id}:events"
    await redis.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=200,
        )
        now = datetime.now(UTC)
        await sink.append(
            OutboundStreamEvent(
                root=OutboundAgentEvent(
                    data=AgentEventEnvelope(
                        conversation_id=str(conversation_id),
                        turn_id=str(turn_id),
                        type=AgentEventType.LOOP_STARTED,
                        created_at=now,
                        data=LoopStartedData(provider="openai", model="gpt-4o-mini"),
                    )
                )
            )
        )
        for idx in range(10):
            await sink.append(
                OutboundStreamEvent(
                    root=OutboundChatCompletion(
                        data=OpenAIChatCompletionChunk(
                            id="chatcmpl_f10_throttle",
                            created=int(now.timestamp()),
                            model="gpt-4o-mini",
                            choices=(
                                ChatCompletionChoice(
                                    delta=ChatCompletionDelta(
                                        role="assistant" if idx == 0 else None,
                                        content=f"tok-{idx} ",
                                    ),
                                    finish_reason=None,
                                ),
                            ),
                        )
                    )
                )
            )

        # Simulate Turn completing right during the DB poll after an empty read_after.
        class _TransitionOnPollAccess(BaseConversationStreamAccess):
            async def get_turn_stream_state(
                self,
                user_id: int,
                conv_id: int,
                t_id: int,
            ) -> TurnStreamState | None:
                await sink.append(
                    OutboundStreamEvent(
                        root=OutboundChatCompletion(
                            data=OpenAIChatCompletionChunk(
                                id="chatcmpl_f10_throttle",
                                created=int(now.timestamp()),
                                model="gpt-4o-mini",
                                choices=(
                                    ChatCompletionChoice(
                                        delta=ChatCompletionDelta(content="final-tail"),
                                        finish_reason=None,
                                    ),
                                ),
                            )
                        )
                    )
                )
                await sink.append(
                    OutboundStreamEvent(
                        root=OutboundAgentEvent(
                            data=AgentEventEnvelope(
                                conversation_id=str(conv_id),
                                turn_id=str(t_id),
                                type=AgentEventType.LOOP_COMPLETED,
                                created_at=now,
                                data=LoopCompletedData(
                                    final_message_id="99",
                                    usage=None,
                                    model_calls=1,
                                    tool_calls=0,
                                    first_token_at=now,
                                    finished_at=now,
                                ),
                            )
                        )
                    )
                )
                await sink.append(OutboundStreamEvent(root=OutboundDone()))
                return TurnStreamState(
                    user_id=user_id,
                    conversation_id=conv_id,
                    turn_id=t_id,
                    turn_status=TurnStatus.COMPLETED,
                )

        auth_checks = 0

        async def passive_session_is_valid() -> bool:
            nonlocal auth_checks
            auth_checks += 1
            return True

        service = ConversationStreamingService(
            redis,
            _TransitionOnPollAccess(),
            heartbeat_seconds=0.05,
            event_ttl_seconds=120,
        )
        initial_state = TurnStreamState(
            user_id=1,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.RUNNING,
        )
        frames = [
            frame
            async for frame in service.stream(
                state=initial_state,
                cursor=RedisStreamId.parse("0-0"),
                passive_session_is_valid=passive_session_is_valid,
            )
        ]
        joined = "".join(frames)
        assert "final-tail" in joined
        assert "agent.loop.completed" in joined
        assert "data: [DONE]" in joined
        # 10 initial tokens + 1 idle poll must NOT execute 10+ passive checks.
        assert auth_checks <= 2
    finally:
        await redis.delete(key)
        await redis.aclose()


async def test_redis_session_tolerates_bounded_ntp_backward_clock_skew(
    settings: Settings,
) -> None:
    redis = Redis.from_url(str(settings.redis.url), decode_responses=True)
    auth_settings: AuthSettings = settings.auth
    codec = HmacTokenCodec(auth_settings)
    store = RedisSessionStore(redis, auth_settings, codec)
    issued = await store.issue(user_id=77)
    key = f"{auth_settings.session.namespace}{issued.key_digest.reveal()}"
    try:
        # Simulate a 2-second backward NTP clock step (last_seen is 2000ms ahead of Redis TIME).
        future_2s = int(time.time() * 1000) + 2_000
        await redis.hset(key, "last_seen_at_ms", str(future_2s))
        passive = await store.passive_check(issued.token)
        assert passive.status is SessionCheckStatus.VALID
        active = await store.active_check(issued.token)
        assert active.status is SessionCheckStatus.VALID

        # Extreme future skew (60s > 5s tolerance) is still rejected as corrupt and deleted.
        future_60s = int(time.time() * 1000) + 60_000
        await redis.hset(key, "last_seen_at_ms", str(future_60s))
        corrupt = await store.passive_check(issued.token)
        assert corrupt.status is SessionCheckStatus.CORRUPT
        assert not await redis.exists(key)
    finally:
        await redis.delete(key)
        await redis.aclose()


async def test_login_redis_failure_preserves_existing_old_session(
    session_factory: AsyncSessionFactory,
    settings: Settings,
) -> None:
    codec = HmacTokenCodec(settings.auth)
    backing_store = FakeSessionStore()

    class _FailOnSecondIssueStore(FakeSessionStore):
        def __init__(self) -> None:
            super().__init__()
            self.fail_issue = False

        async def issue(
            self,
            *,
            user_id: int,
            old_token: SessionToken | None = None,
        ) -> IssuedSession:
            if self.fail_issue:
                raise AuthServiceUnavailable("redis down")
            return await backing_store.issue(user_id=user_id, old_token=old_token)

        async def revoke(self, token: SessionToken) -> None:
            await backing_store.revoke(token)

    flaky_store = _FailOnSecondIssueStore()
    service = AuthenticationService(
        session_factory,
        EmailNormalizer(),
        FakePasswordHasher(),
        flaky_store,
        codec,
    )
    registered = await service.register(
        email="keepold@example.com",
        display_name="Keep Old",
        password="correct horse battery staple",
    )
    flaky_store.fail_issue = True
    with pytest.raises(AuthServiceUnavailable):
        await service.login(
            email="keepold@example.com",
            password="correct horse battery staple",
            old_token=registered.token,
        )
    # Old session must still exist when the new session issuance fails.
    assert (await backing_store.passive_check(registered.token)).status is SessionCheckStatus.VALID


async def test_password_hasher_waiter_waking_after_aclose_raises_unavailable(
    settings: Settings,
) -> None:
    narrow_executor = settings.auth.password.executor.model_copy(
        update={"workers": 1, "queue_size": 0, "queue_timeout_seconds": 1.0}
    )
    narrow_password = settings.auth.password.model_copy(update={"executor": narrow_executor})
    narrow_auth = settings.auth.model_copy(update={"password": narrow_password})
    hasher = BoundedArgon2PasswordHasher(narrow_auth, PasswordPolicy())

    # Hold the single capacity permit directly so a waiter blocks on _capacity.acquire().
    await hasher._capacity.acquire()
    waiter = asyncio.create_task(hasher.hash_password("valid password phrase"))
    await asyncio.sleep(0)

    close_task = asyncio.create_task(hasher.aclose())
    await asyncio.sleep(0)
    # Releasing the permit wakes the waiter AFTER self._closed is True.
    hasher._capacity.release()

    with pytest.raises(AuthServiceUnavailable):
        await waiter
    await close_task


async def test_security_rejects_cross_origin_before_reading_body_and_trace_is_405(
    settings: Settings,
) -> None:
    app = create_app(settings)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # app.state.ready is False before lifespan -> /health/ready must return 503.
            not_ready = await client.get("/api/v1/health/ready")
            assert not_ready.status_code == 503
            assert not_ready.json()["error"]["code"] == "service_not_ready"

            # TRACE on known v1 route must return 405 method_not_allowed, not 404.
            trace_resp = await client.request("TRACE", "/api/v1/health/live")
            assert trace_resp.status_code == 405
            assert trace_resp.json()["error"]["code"] == "method_not_allowed"

            # Oversized streaming body from cross-origin must fail with 403 before consuming stream.
            chunks_yielded = 0

            async def _huge_stream() -> AsyncIterator[bytes]:
                nonlocal chunks_yielded
                for _ in range(100):
                    chunks_yielded += 1
                    yield b"x" * 1024

            cross_origin = await client.post(
                "/api/v1/auth/login",
                content=_huge_stream(),
                headers={
                    "Origin": "http://evil.example",
                    "Content-Type": "application/json",
                },
            )
            assert cross_origin.status_code == 403
            assert cross_origin.json()["error"]["code"] == "csrf_failed"
            assert chunks_yielded == 0

            # Same-origin streaming body exceeding 4 KiB aborts early instead of reading all 100 KiB.
            auth_chunks = 0

            async def _oversized_auth_stream() -> AsyncIterator[bytes]:
                nonlocal auth_chunks
                for _ in range(100):
                    auth_chunks += 1
                    yield b"x" * 1024

            oversized = await client.post(
                "/api/v1/auth/login",
                content=_oversized_auth_stream(),
                headers={
                    "Origin": str(settings.application.base_url).rstrip("/"),
                    "Content-Type": "application/json",
                },
            )
            assert oversized.status_code == 422
            assert oversized.json()["error"]["code"] == "request_validation_failed"
            assert auth_chunks <= 6
    finally:
        resources = app.state.resources
        await resources.password_hasher.aclose()
        await resources.sse_redis.aclose()
        await resources.redis.aclose()
        await resources.engine.dispose()


async def test_web_fetch_sends_identity_encoding_and_pinned_backend_connects_to_pinned_ip() -> None:
    captured_headers: dict[str, str] = {}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update({k.lower(): v for k, v in request.headers.items()})
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"hello plain",
        )

    async def _resolver(host: str, port: int) -> tuple[str, ...]:
        del host, port
        return ("93.184.216.34",)

    tool = create_web_fetch_tool(
        allowed_hosts=frozenset({"example.com"}),
        request_timeout_seconds=5.0,
        max_response_bytes=1024,
        host_resolver=_resolver,
        transport_factory=lambda: httpx.MockTransport(_mock_handler),
    )
    args = tool.args_schema.model_validate({"url": "https://example.com/doc"})
    output = await tool.handler(
        args,
        AgentExecutionContext(user_id=1, conversation_id=2, request_message_id=3, turn_id=4),
    )
    assert cast(dict[str, object], output.root)["ok"] is True
    assert captured_headers.get("accept-encoding") == "identity"

    # Verify _PinnedPublicNetworkBackend connects to pinned IP instead of re-resolving hostname.
    backend = _PinnedPublicNetworkBackend(("93.184.216.34",))
    connected_targets: list[tuple[str, int]] = []

    class _RecordingInner:
        async def connect_tcp(
            self,
            host: str,
            port: int,
            **kwargs: object,
        ) -> object:
            del kwargs
            connected_targets.append((host, port))
            return object()

    backend._inner = _RecordingInner()  # type: ignore[assignment]
    await backend.connect_tcp("rebinding-attacker.example", 443)
    assert connected_targets == [("93.184.216.34", 443)]
