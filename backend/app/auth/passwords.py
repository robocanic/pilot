"""Argon2id password policy and bounded asynchronous hashing adapter."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TypeVar, cast

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.low_level import Type
from backend.app.auth.contracts import BasePasswordHasher
from backend.app.auth.models import (
    AuthServiceUnavailable,
    PasswordPolicyViolation,
    PasswordVerification,
)
from backend.app.common.config import AuthSettings
from pydantic import SecretStr

_RESULT = TypeVar("_RESULT")
_DUMMY_PHC = (
    "$argon2id$v=19$m=19456,t=2,p=1$MDEyMzQ1Njc4OWFiY2RlZg$"
    "gGBk7BXwfeWssjmkdJWL1lFuVMDIh8yDDlEF3FuC4zo"
)


class PasswordPolicy:
    """Validate passwords before any memory-intensive Argon2 work."""

    def validate(self, password: str) -> str:
        """Return the unmodified password or raise a stable policy code."""
        if len(password) < 8:
            raise PasswordPolicyViolation("password_too_short")
        if len(password) > 32:
            raise PasswordPolicyViolation("password_too_long")
        if "\x00" in password:
            raise PasswordPolicyViolation("password_contains_nul")
        return password


class BoundedArgon2PasswordHasher(BasePasswordHasher):
    """Run explicit Argon2id parameters on an application-owned bounded pool."""

    def __init__(self, settings: AuthSettings, policy: PasswordPolicy) -> None:
        self._policy = policy
        argon2 = settings.password.argon2
        executor = settings.password.executor
        self._hasher = PasswordHasher(
            time_cost=argon2.time_cost,
            memory_cost=argon2.memory_cost_kib,
            parallelism=argon2.parallelism,
            hash_len=argon2.hash_length,
            salt_len=argon2.salt_length,
            type=Type.ID,
        )
        self._executor = ThreadPoolExecutor(
            max_workers=executor.workers,
            thread_name_prefix="mera-auth-password",
        )
        self._capacity = asyncio.Semaphore(executor.workers + executor.queue_size)
        self._queue_timeout = executor.queue_timeout_seconds
        self._operation_timeout = executor.operation_timeout_seconds
        self._jobs: set[asyncio.Future[object]] = set()
        self._closed = False

    async def hash_password(self, password: str) -> SecretStr:
        candidate = self._policy.validate(password)
        result = await self._run(self._hasher.hash, candidate)
        return SecretStr(result)

    async def verify_password(
        self,
        password: str,
        password_hash: SecretStr,
    ) -> PasswordVerification:
        return await self._run(
            self._verify_sync,
            password,
            password_hash.get_secret_value(),
        )

    async def verify_dummy(self, password: str) -> None:
        await self._run(self._verify_sync, password, _DUMMY_PHC)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        deadline = time.monotonic() + self._operation_timeout
        try:
            while self._jobs:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                pending = tuple(self._jobs)
                _, unfinished = await asyncio.wait(pending, timeout=remaining)
                if unfinished:
                    for future in unfinished:
                        future.cancel()
                    break
        finally:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def _verify_sync(self, password: str, encoded_hash: str) -> PasswordVerification:
        try:
            self._hasher.verify(encoded_hash, password)
        except VerifyMismatchError:
            return PasswordVerification(is_valid=False)
        except InvalidHashError:
            return PasswordVerification(is_valid=False, invalid_hash=True)
        except VerificationError:
            return PasswordVerification(is_valid=False, invalid_hash=True)
        return PasswordVerification(
            is_valid=True,
            needs_rehash=self._hasher.check_needs_rehash(encoded_hash),
        )

    async def _run(
        self,
        function: Callable[..., _RESULT],
        *arguments: object,
    ) -> _RESULT:
        if self._closed:
            raise AuthServiceUnavailable("password hasher is closed")
        try:
            await asyncio.wait_for(self._capacity.acquire(), timeout=self._queue_timeout)
        except TimeoutError as error:
            raise AuthServiceUnavailable("password hasher capacity is exhausted") from error

        if self._closed:
            self._capacity.release()
            raise AuthServiceUnavailable("password hasher is closed")

        loop = asyncio.get_running_loop()
        try:
            concurrent_future: Future[_RESULT] = self._executor.submit(function, *arguments)
        except RuntimeError as error:
            self._capacity.release()
            raise AuthServiceUnavailable("password hasher is closed") from error
        except BaseException:
            self._capacity.release()
            raise

        async_future = asyncio.wrap_future(concurrent_future, loop=loop)
        tracked = cast(asyncio.Future[object], async_future)
        self._jobs.add(tracked)

        def release_capacity(_: Future[_RESULT]) -> None:
            try:
                loop.call_soon_threadsafe(self._complete_job, tracked)
            except RuntimeError:
                return

        concurrent_future.add_done_callback(release_capacity)
        try:
            return await asyncio.wait_for(
                asyncio.shield(async_future),
                timeout=self._operation_timeout,
            )
        except TimeoutError as error:
            concurrent_future.cancel()
            raise AuthServiceUnavailable("password operation timed out") from error
        except asyncio.CancelledError:
            concurrent_future.cancel()
            raise

    def _complete_job(self, future: asyncio.Future[object]) -> None:
        self._jobs.discard(future)
        if future.done() and not future.cancelled():
            _ = future.exception()
        self._capacity.release()
