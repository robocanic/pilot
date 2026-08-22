"""Real PostgreSQL and Redis authentication service integration tests."""

import pytest
from backend.app.auth import (
    BoundedArgon2PasswordHasher,
    EmailNormalizer,
    PasswordPolicy,
)
from backend.app.auth.sessions import HmacTokenCodec, RedisSessionStore
from backend.app.common.config import AuthSettings
from backend.app.db import AsyncSessionFactory, RecordStatus, User
from backend.app.services.authentication import (
    AuthenticationRequired,
    AuthenticationService,
    InvalidCredentials,
    RegistrationEmailUnavailable,
)
from redis.asyncio import Redis
from sqlalchemy import func, select, update

pytestmark = pytest.mark.asyncio


def _service(
    session_factory: AsyncSessionFactory,
    redis: Redis,
    settings: AuthSettings,
) -> tuple[AuthenticationService, BoundedArgon2PasswordHasher]:
    codec = HmacTokenCodec(settings)
    hasher = BoundedArgon2PasswordHasher(settings, PasswordPolicy())
    return (
        AuthenticationService(
            session_factory,
            EmailNormalizer(),
            hasher,
            RedisSessionStore(redis, settings, codec),
            codec,
        ),
        hasher,
    )


async def test_register_rotate_logout_and_login_round_trip(
    auth_session_factory: AsyncSessionFactory,
    auth_redis: Redis,
    auth_settings: AuthSettings,
) -> None:
    service, hasher = _service(auth_session_factory, auth_redis, auth_settings)
    try:
        registered = await service.register(
            email=" User@Example.COM ",
            display_name=" Pilot User ",
            password="a unique password phrase",
        )
        assert registered.user.email == "User@example.com"
        assert registered.user.role.value == "user"
        assert (await service.authenticate_active(registered.token)).user.id == (registered.user.id)

        logged_in = await service.login(
            email="user@example.com",
            password="a unique password phrase",
            old_token=registered.token,
        )
        with pytest.raises(AuthenticationRequired):
            await service.authenticate_passive(registered.token)
        assert (await service.authenticate_passive(logged_in.token)).user.id == (registered.user.id)

        await service.logout(logged_in.token)
        with pytest.raises(AuthenticationRequired):
            await service.authenticate_active(logged_in.token)

        relogged = await service.login(
            email="USER@EXAMPLE.COM",
            password="a unique password phrase",
        )
        assert relogged.user.id == registered.user.id
    finally:
        await hasher.aclose()


async def test_duplicate_wrong_password_and_deleted_user_paths(
    auth_session_factory: AsyncSessionFactory,
    auth_redis: Redis,
    auth_settings: AuthSettings,
) -> None:
    service, hasher = _service(auth_session_factory, auth_redis, auth_settings)
    try:
        registered = await service.register(
            email="owner@example.com",
            display_name="Owner",
            password="another unique password",
        )
        with pytest.raises(RegistrationEmailUnavailable):
            await service.register(
                email="OWNER@example.com",
                display_name="Duplicate",
                password="yet another unique password",
            )
        with pytest.raises(InvalidCredentials):
            await service.login(
                email="owner@example.com",
                password="the wrong password phrase",
            )
        with pytest.raises(InvalidCredentials):
            await service.login(
                email="missing@example.com",
                password="the wrong password phrase",
            )

        async with auth_session_factory() as session, session.begin():
            await session.execute(
                update(User)
                .where(User.id == registered.user.id)
                .values(status=RecordStatus.DELETED, updated_at=func.clock_timestamp())
            )
        with pytest.raises(AuthenticationRequired):
            await service.authenticate_active(registered.token)
        assert not await auth_redis.exists(
            f"{auth_settings.session.namespace}{registered.key_digest.reveal()}"
        )
        async with auth_session_factory() as session:
            count = await session.scalar(select(func.count()).select_from(User))
        assert count == 1
    finally:
        await hasher.aclose()


@pytest.mark.parametrize("missing_field", ["email", "password_hash"])
async def test_legacy_incomplete_user_session_is_revoked(
    missing_field: str,
    auth_session_factory: AsyncSessionFactory,
    auth_redis: Redis,
    auth_settings: AuthSettings,
) -> None:
    service, hasher = _service(auth_session_factory, auth_redis, auth_settings)
    try:
        registered = await service.register(
            email="legacy@example.com",
            display_name="Legacy",
            password="legacy account password",
        )
        async with auth_session_factory() as session, session.begin():
            statement = (
                update(User)
                .where(User.id == registered.user.id)
                .values({missing_field: None})
            )
            await session.execute(statement)

        with pytest.raises(AuthenticationRequired):
            await service.authenticate_active(registered.token)
        assert not await auth_redis.exists(
            f"{auth_settings.session.namespace}{registered.key_digest.reveal()}"
        )
    finally:
        await hasher.aclose()
