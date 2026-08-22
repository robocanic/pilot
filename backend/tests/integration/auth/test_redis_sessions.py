"""Real Redis Session Lua contract tests."""

import pytest
from backend.app.auth import AuthServiceUnavailable, SessionCheckStatus
from backend.app.auth.sessions import HmacTokenCodec, RedisSessionStore
from backend.app.common.config import AuthSettings
from redis.asyncio import Redis

pytestmark = pytest.mark.asyncio


async def test_issue_hash_schema_active_passive_rotate_and_revoke(
    auth_redis: Redis,
    auth_settings: AuthSettings,
) -> None:
    codec = HmacTokenCodec(auth_settings)
    store = RedisSessionStore(auth_redis, auth_settings, codec)
    issued = await store.issue(user_id=42)
    key = f"{auth_settings.session.namespace}{issued.key_digest.reveal()}"

    assert issued.token.reveal() not in key
    assert issued.csrf_token.reveal() not in key
    values = await auth_redis.hgetall(key)
    assert set(values) == {
        "schema_version",
        "user_id",
        "created_at_ms",
        "last_seen_at_ms",
        "absolute_expires_at_ms",
    }
    assert values["schema_version"] == "1"
    assert values["user_id"] == "42"
    assert 0 < await auth_redis.pttl(key) <= 43_200_000

    await auth_redis.pexpire(key, 2_000)
    passive = await store.passive_check(issued.token)
    passive_ttl = await auth_redis.pttl(key)
    assert passive.status is SessionCheckStatus.VALID
    assert 0 < passive_ttl <= 2_000

    active = await store.active_check(issued.token)
    assert active.status is SessionCheckStatus.VALID
    assert not active.last_seen_updated
    assert await auth_redis.pttl(key) > 40_000_000

    await auth_redis.hset(
        key,
        mapping={"created_at_ms": "1", "last_seen_at_ms": "1"},
    )
    delayed_active = await store.active_check(issued.token)
    assert delayed_active.status is SessionCheckStatus.VALID
    assert delayed_active.last_seen_updated

    rotated = await store.issue(user_id=42, old_token=issued.token)
    assert not await auth_redis.exists(key)
    assert (await store.passive_check(rotated.token)).status is SessionCheckStatus.VALID
    await store.revoke(rotated.token)
    assert (await store.active_check(rotated.token)).status is SessionCheckStatus.MISSING


async def test_corrupt_and_absolute_expired_sessions_are_deleted(
    auth_redis: Redis,
    auth_settings: AuthSettings,
) -> None:
    codec = HmacTokenCodec(auth_settings)
    store = RedisSessionStore(auth_redis, auth_settings, codec)
    corrupt = await store.issue(user_id=5)
    corrupt_key = f"{auth_settings.session.namespace}{corrupt.key_digest.reveal()}"
    await auth_redis.hset(corrupt_key, "unexpected", "value")
    assert (await store.passive_check(corrupt.token)).status is SessionCheckStatus.CORRUPT
    assert not await auth_redis.exists(corrupt_key)

    expired = await store.issue(user_id=6)
    expired_key = f"{auth_settings.session.namespace}{expired.key_digest.reveal()}"
    await auth_redis.hset(
        expired_key,
        mapping={
            "created_at_ms": "1",
            "last_seen_at_ms": "1",
            "absolute_expires_at_ms": "2",
        },
    )
    assert (await store.active_check(expired.token)).status is SessionCheckStatus.EXPIRED
    assert not await auth_redis.exists(expired_key)


async def test_closed_real_redis_is_unavailable_not_missing(
    auth_settings: AuthSettings,
) -> None:
    unavailable_session = auth_settings.session.model_copy(
        update={"redis_operation_timeout_seconds": 0.1}
    )
    unavailable_settings = auth_settings.model_copy(update={"session": unavailable_session})
    unavailable_redis = Redis.from_url(
        "redis://127.0.0.1:1/0",
        decode_responses=True,
        socket_connect_timeout=0.1,
    )
    codec = HmacTokenCodec(unavailable_settings)
    store = RedisSessionStore(unavailable_redis, unavailable_settings, codec)
    token = codec.generate()
    try:
        with pytest.raises(AuthServiceUnavailable):
            await store.passive_check(token)
    finally:
        await unavailable_redis.aclose()
