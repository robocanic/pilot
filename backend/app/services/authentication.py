"""Local account registration, login, logout, and Session orchestration."""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass

from backend.app.auth import (
    BaseEmailNormalizer,
    BasePasswordHasher,
    BaseSessionStore,
    BaseTokenCodec,
    CsrfToken,
    IssuedSession,
    SessionKeyDigest,
    SessionToken,
)
from backend.app.auth.models import AuthServiceUnavailable
from backend.app.db.entities import EmailUnavailable, UserRecord
from backend.app.db.repositories.users import UserRepository
from backend.app.db.session import AsyncSessionFactory
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


class AuthenticationRejected(Exception):
    """Base stable authentication rejection consumed by the HTTP adapter."""


class InvalidCredentials(AuthenticationRejected):
    """The login identifier/password pair is invalid."""


class AuthenticationRequired(AuthenticationRejected):
    """A protected operation has no valid Session."""


class RegistrationEmailUnavailable(AuthenticationRejected):
    """A normal account already owns the registration email."""


class DisplayNameInvalid(AuthenticationRejected):
    """A registration display name violates the public boundary."""


class AuthenticatedSession(BaseModel):
    """Authenticated HTTP-bound identity without infrastructure records."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user: UserRecord
    token: SessionToken
    key_digest: SessionKeyDigest
    csrf_token: CsrfToken


@dataclass(frozen=True, slots=True)
class _VerifiedCredential:
    user_id: int
    password_hash: str
    needs_rehash: bool


class AuthenticationService:
    """Coordinate permanent User data with temporary Redis authentication state."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        email_normalizer: BaseEmailNormalizer,
        password_hasher: BasePasswordHasher,
        session_store: BaseSessionStore,
        token_codec: BaseTokenCodec,
    ) -> None:
        self._session_factory = session_factory
        self._email_normalizer = email_normalizer
        self._password_hasher = password_hasher
        self._session_store = session_store
        self._token_codec = token_codec

    async def register(
        self,
        *,
        email: str,
        display_name: str,
        password: str,
        old_token: SessionToken | None = None,
    ) -> AuthenticatedSession:
        normalized_email = self._email_normalizer.normalize(email)
        normalized_name = display_name.strip()
        if not 1 <= len(normalized_name) <= 200:
            raise DisplayNameInvalid
        password_hash = await self._password_hasher.hash_password(password)
        issued: IssuedSession | None = None
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    user = await UserRepository(session).create_registered_user(
                        normalized_email=normalized_email,
                        display_name=normalized_name,
                        password_hash=password_hash,
                    )
                    issued = await self._session_store.issue(
                        user_id=user.id,
                        old_token=old_token,
                    )
        except EmailUnavailable as error:
            raise RegistrationEmailUnavailable from error
        except SQLAlchemyError as error:
            if issued is not None:
                await self._best_effort_revoke(issued.token)
            raise AuthServiceUnavailable("user store is unavailable") from error
        except BaseException:
            if issued is not None:
                await self._best_effort_revoke(issued.token)
            raise
        if issued is None:
            raise AuthServiceUnavailable("registration did not create a session")
        return self._result(user, issued)

    async def login(
        self,
        *,
        email: str,
        password: str,
        old_token: SessionToken | None = None,
    ) -> AuthenticatedSession:
        normalized_email = self._email_normalizer.normalize(email)
        credential = await self._verify_credential(normalized_email, password)
        if credential is None:
            raise InvalidCredentials

        replacement_hash = None
        if credential.needs_rehash:
            try:
                replacement_hash = await self._password_hasher.hash_password(password)
            except AuthServiceUnavailable:
                logger.warning("auth_password_rehash_skipped")

        issued: IssuedSession | None = None
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    users = UserRepository(session)
                    user = await users.get_normal_by_id(credential.user_id)
                    if (
                        user is None
                        or user.password_hash is None
                        or not hmac.compare_digest(
                            user.password_hash.get_secret_value(),
                            credential.password_hash,
                        )
                    ):
                        raise InvalidCredentials
                    issued = await self._session_store.issue(
                        user_id=user.id,
                        old_token=old_token,
                    )
                    if replacement_hash is not None:
                        updated = await users.compare_and_swap_password_hash(
                            user_id=user.id,
                            expected_hash=user.password_hash,
                            replacement_hash=replacement_hash,
                        )
                        if not updated:
                            logger.warning("auth_password_rehash_cas_missed")
        except SQLAlchemyError as error:
            if issued is not None:
                await self._best_effort_revoke(issued.token)
            raise AuthServiceUnavailable("user store is unavailable") from error
        except BaseException:
            if issued is not None:
                await self._best_effort_revoke(issued.token)
            raise
        if issued is None:
            raise AuthServiceUnavailable("login did not create a session")
        return self._result(user, issued)

    async def authenticate_active(self, token: SessionToken) -> AuthenticatedSession:
        check = await self._session_store.active_check(token)
        return await self._authenticated_from_check(token, check.user_id, check.key_digest)

    async def authenticate_passive(self, token: SessionToken) -> AuthenticatedSession:
        check = await self._session_store.passive_check(token)
        return await self._authenticated_from_check(token, check.user_id, check.key_digest)

    async def logout(self, token: SessionToken) -> None:
        await self._session_store.revoke(token)

    async def _verify_credential(
        self,
        normalized_email: str,
        password: str,
    ) -> _VerifiedCredential | None:
        try:
            async with self._session_factory() as session:
                user = await UserRepository(session).get_normal_by_normalized_email(
                    normalized_email
                )
        except SQLAlchemyError as error:
            raise AuthServiceUnavailable("user store is unavailable") from error
        if user is None or user.password_hash is None:
            await self._password_hasher.verify_dummy(password)
            return None
        result = await self._password_hasher.verify_password(password, user.password_hash)
        if not result.is_valid:
            if result.invalid_hash:
                logger.warning("auth_password_hash_invalid", extra={"user_id": user.id})
            return None
        return _VerifiedCredential(
            user_id=user.id,
            password_hash=user.password_hash.get_secret_value(),
            needs_rehash=result.needs_rehash,
        )

    async def _authenticated_from_check(
        self,
        token: SessionToken,
        user_id: int | None,
        key_digest: SessionKeyDigest | None,
    ) -> AuthenticatedSession:
        if user_id is None or key_digest is None:
            raise AuthenticationRequired
        try:
            async with self._session_factory() as session:
                user = await UserRepository(session).get_normal_by_id(user_id)
        except SQLAlchemyError as error:
            raise AuthServiceUnavailable("user store is unavailable") from error
        if user is None or user.email is None or user.password_hash is None:
            await self._best_effort_revoke(token)
            raise AuthenticationRequired
        return AuthenticatedSession(
            user=user,
            token=token,
            key_digest=key_digest,
            csrf_token=self._token_codec.csrf_token(token),
        )

    async def _best_effort_revoke(self, token: SessionToken) -> None:
        try:
            await self._session_store.revoke(token)
        except AuthServiceUnavailable:
            logger.warning("auth_session_compensation_failed")

    @staticmethod
    def _result(user: UserRecord, issued: IssuedSession) -> AuthenticatedSession:
        return AuthenticatedSession(
            user=user,
            token=issued.token,
            key_digest=issued.key_digest,
            csrf_token=issued.csrf_token,
        )
