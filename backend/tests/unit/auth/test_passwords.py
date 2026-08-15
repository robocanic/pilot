"""Password policy and bounded Argon2 adapter tests."""

import pytest
from argon2 import PasswordHasher
from argon2.low_level import Type
from backend.app.auth import (
    AuthServiceUnavailable,
    BoundedArgon2PasswordHasher,
    PasswordPolicy,
    PasswordPolicyViolation,
)
from backend.app.common.config import AuthSettings
from pydantic import SecretStr


def test_password_policy_preserves_valid_unicode_and_spaces() -> None:
    policy = PasswordPolicy()
    password = "  一个足够长的密码短语 password  "

    assert policy.validate(password) == password


@pytest.mark.parametrize("password", ["x" * 8, "x" * 32])
def test_password_policy_accepts_inclusive_length_boundaries(password: str) -> None:
    assert PasswordPolicy().validate(password) == password


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("x" * 7, "password_too_short"),
        ("x" * 33, "password_too_long"),
        ("long-enough\x00password", "password_contains_nul"),
    ],
)
def test_password_policy_rejects_frozen_boundaries(password: str, code: str) -> None:
    with pytest.raises(PasswordPolicyViolation) as captured:
        PasswordPolicy().validate(password)

    assert captured.value.code == code


def test_password_policy_does_not_apply_a_common_password_blacklist() -> None:
    password = "QWERTYUIOPASDFGH"

    assert PasswordPolicy().validate(password) == password


@pytest.mark.asyncio
async def test_argon2_hash_verify_mismatch_dummy_and_rehash() -> None:
    settings = AuthSettings()
    adapter = BoundedArgon2PasswordHasher(settings, PasswordPolicy())
    password = "a unique password phrase"
    try:
        encoded = await adapter.hash_password(password)
        assert encoded.get_secret_value().startswith("$argon2id$v=19$m=19456,t=2,p=1$")
        valid = await adapter.verify_password(password, encoded)
        assert valid.is_valid
        assert not valid.needs_rehash
        assert not valid.invalid_hash
        mismatch = await adapter.verify_password("different password phrase", encoded)
        assert not mismatch.is_valid

        old_hash = PasswordHasher(
            time_cost=1,
            memory_cost=19_456,
            parallelism=1,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        ).hash(password)
        old_result = await adapter.verify_password(password, SecretStr(old_hash))
        assert old_result.is_valid
        assert old_result.needs_rehash

        await adapter.verify_dummy("an arbitrary missing-user password")
        invalid = await adapter.verify_password(password, SecretStr("not-a-phc"))
        assert not invalid.is_valid
        assert invalid.invalid_hash
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_closed_password_hasher_rejects_new_work() -> None:
    adapter = BoundedArgon2PasswordHasher(AuthSettings(), PasswordPolicy())
    await adapter.aclose()

    with pytest.raises(AuthServiceUnavailable, match="closed"):
        await adapter.hash_password("a unique password phrase")
