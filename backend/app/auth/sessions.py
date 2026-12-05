"""Opaque token codec and Redis-backed browser Session adapter."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets
from collections.abc import Awaitable, Sequence
from pathlib import Path
from typing import cast

from backend.app.auth.contracts import BaseSessionStore, BaseTokenCodec
from backend.app.auth.models import (
    AuthServiceUnavailable,
    CsrfToken,
    IssuedSession,
    SessionCheck,
    SessionCheckStatus,
    SessionKeyDigest,
    SessionToken,
    SessionTokenInvalid,
)
from backend.app.common.config import AuthSettings
from redis.asyncio import Redis
from redis.commands.core import AsyncScript
from redis.exceptions import RedisError

_SESSION_DOMAIN = b"mera-session-v1\0"
_CSRF_DOMAIN = b"mera-csrf-v1\0"
_LUA_DIRECTORY = Path(__file__).with_name("lua")
_MAX_CLOCK_SKEW_MS = 5_000


class HmacTokenCodec(BaseTokenCodec):
    """Generate and derive separated session/CSRF values."""

    def __init__(self, settings: AuthSettings) -> None:
        self._session_secret = (
            settings.secrets.session_digest_secret.get_secret_value().encode()
        )
        self._csrf_secret = (
            settings.secrets.csrf_derivation_secret.get_secret_value().encode()
        )

    def generate(self) -> SessionToken:
        return SessionToken(self._encode(secrets.token_bytes(32)))

    def parse(self, value: str) -> SessionToken:
        token = SessionToken(value)
        raw = self._decode(token)
        if len(raw) != 32 or self._encode(raw) != value:
            raise SessionTokenInvalid("session token must encode exactly 32 bytes")
        return token

    def digest(self, token: SessionToken) -> SessionKeyDigest:
        digest = hmac.new(
            self._session_secret,
            _SESSION_DOMAIN + self._decode(token),
            hashlib.sha256,
        ).hexdigest()
        return SessionKeyDigest(digest)

    def csrf_token(self, token: SessionToken) -> CsrfToken:
        digest = hmac.new(
            self._csrf_secret,
            _CSRF_DOMAIN + self._decode(token),
            hashlib.sha256,
        ).digest()
        return CsrfToken(self._encode(digest))

    def verify_csrf(self, token: SessionToken, supplied: str) -> bool:
        try:
            candidate = CsrfToken(supplied)
        except ValueError:
            return False
        return hmac.compare_digest(self.csrf_token(token).reveal(), candidate.reveal())

    @staticmethod
    def _encode(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")

    @staticmethod
    def _decode(token: SessionToken) -> bytes:
        try:
            return base64.b64decode(token.reveal() + "=", altchars=b"-_", validate=True)
        except (ValueError, UnicodeError) as error:
            raise SessionTokenInvalid("session token is not valid base64url") from error


class RedisSessionStore(BaseSessionStore):
    """Atomically create, validate, renew, and revoke Redis Sessions."""

    def __init__(
        self,
        redis: Redis,
        settings: AuthSettings,
        token_codec: BaseTokenCodec,
    ) -> None:
        self._redis = redis
        self._codec = token_codec
        session = settings.session
        self._namespace = session.namespace
        self._idle_ms = session.idle_ttl_seconds * 1_000
        self._absolute_ms = session.absolute_ttl_seconds * 1_000
        self._write_interval_ms = session.last_seen_write_interval_seconds * 1_000
        self._timeout = session.redis_operation_timeout_seconds
        self._create_script = redis.register_script(
            (_LUA_DIRECTORY / "create_or_rotate.lua").read_text()
        )
        self._check_script = redis.register_script(
            (_LUA_DIRECTORY / "check_session.lua").read_text()
        )

    async def issue(
        self,
        *,
        user_id: int,
        old_token: SessionToken | None = None,
    ) -> IssuedSession:
        if user_id <= 0:
            raise ValueError("session user_id must be positive")
        old_key = self._key(self._codec.digest(old_token)) if old_token is not None else ""
        for _ in range(3):
            token = self._codec.generate()
            digest = self._codec.digest(token)
            new_key = self._key(digest)
            try:
                result = await self._eval(
                    self._create_script,
                    (new_key, old_key),
                    (str(user_id), str(self._idle_ms), str(self._absolute_ms)),
                )
            except BaseException:
                await self._best_effort_delete_key(new_key)
                raise
            if result[0] == "created":
                return IssuedSession(
                    token=token,
                    key_digest=digest,
                    csrf_token=self._codec.csrf_token(token),
                )
            if result[0] != "collision":
                raise AuthServiceUnavailable("session could not be created")
        raise AuthServiceUnavailable("session token collision limit was reached")

    async def active_check(self, token: SessionToken) -> SessionCheck:
        digest = self._codec.digest(token)
        result = await self._eval(
            self._check_script,
            (self._key(digest),),
            ("active", str(_MAX_CLOCK_SKEW_MS), str(self._idle_ms), str(self._write_interval_ms)),
        )
        return self._parse_check(result, digest)

    async def passive_check(self, token: SessionToken) -> SessionCheck:
        digest = self._codec.digest(token)
        result = await self._eval(
            self._check_script,
            (self._key(digest),),
            ("passive", str(_MAX_CLOCK_SKEW_MS)),
        )
        return self._parse_check(result, digest)

    async def _best_effort_delete_key(self, key: str) -> None:
        try:
            async with asyncio.timeout(min(self._timeout, 0.5)):
                await self._redis.delete(key)
        except (TimeoutError, RedisError, asyncio.CancelledError):
            return

    async def revoke(self, token: SessionToken) -> None:
        digest = self._codec.digest(token)
        try:
            async with asyncio.timeout(self._timeout):
                await self._redis.delete(self._key(digest))
        except TimeoutError as error:
            raise AuthServiceUnavailable("session store timed out") from error
        except RedisError as error:
            raise AuthServiceUnavailable("session store is unavailable") from error

    def _key(self, digest: SessionKeyDigest) -> str:
        return f"{self._namespace}{digest.reveal()}"

    async def _eval(
        self,
        script: AsyncScript,
        keys: Sequence[str],
        arguments: Sequence[str],
    ) -> tuple[str, ...]:
        try:
            async with asyncio.timeout(self._timeout):
                raw = cast(
                    list[str | bytes],
                    await cast(
                        Awaitable[object],
                        script(keys=keys, args=arguments, client=self._redis),
                    ),
                )
        except TimeoutError as error:
            raise AuthServiceUnavailable("session store timed out") from error
        except RedisError as error:
            raise AuthServiceUnavailable("session store is unavailable") from error
        if not raw:
            raise AuthServiceUnavailable("session script returned no state")
        return tuple(self._text(item) for item in raw)

    @staticmethod
    def _parse_check(
        result: tuple[str, ...],
        digest: SessionKeyDigest,
    ) -> SessionCheck:
        try:
            status = SessionCheckStatus(result[0])
        except ValueError as error:
            raise AuthServiceUnavailable("session script returned an unknown state") from error
        if status is not SessionCheckStatus.VALID:
            return SessionCheck(status=status)
        if len(result) != 4:
            raise AuthServiceUnavailable("session script returned an invalid result")
        try:
            user_id = int(result[1])
            remaining = int(result[2])
            updated = result[3] == "1"
        except ValueError as error:
            raise AuthServiceUnavailable("session script returned invalid integers") from error
        return SessionCheck(
            status=status,
            user_id=user_id,
            key_digest=digest,
            remaining_ttl_ms=remaining,
            last_seen_updated=updated,
        )

    @staticmethod
    def _text(value: str | bytes) -> str:
        return value.decode("ascii") if isinstance(value, bytes) else value
