"""Test-only helpers for seeding authenticated users with explicit IDs."""

from backend.app.db import RecordStatus, UserRecord, UserRepository, UserRole
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

TEST_USER_PASSWORD = "vertical integration password"
_TEST_USER_PASSWORD_HASH = (
    "$argon2id$v=19$m=19456,t=2,p=1$XxLay7Vp0QY4socXrWGdEA$"
    "lokLz9cvS2OLidsfLaTNrYbNKdOpi1KUVbMUBoZiwUM"
)


async def ensure_test_user(
    session: AsyncSession,
    *,
    user_id: int,
    display_name: str,
) -> UserRecord:
    """Create or update a login-capable test user at a deterministic ID."""
    await session.execute(
        text(
            """
            INSERT INTO users (id, email, display_name, role, status, password_hash)
            OVERRIDING SYSTEM VALUE
            VALUES (
                :user_id,
                :email,
                :display_name,
                CAST(:role AS user_role),
                CAST(:status AS record_status),
                :password_hash
            )
            ON CONFLICT (id) DO UPDATE
            SET email = EXCLUDED.email,
                display_name = EXCLUDED.display_name,
                role = EXCLUDED.role,
                status = EXCLUDED.status,
                password_hash = EXCLUDED.password_hash,
                updated_at = clock_timestamp()
            """
        ),
        {
            "user_id": user_id,
            "email": f"test-user-{user_id}@example.com",
            "display_name": display_name,
            "role": UserRole.USER.value,
            "status": RecordStatus.NORMAL.value,
            "password_hash": _TEST_USER_PASSWORD_HASH,
        },
    )
    await session.execute(
        text(
            """
            SELECT setval(
                'users_id_seq',
                GREATEST(
                    (SELECT COALESCE(MAX(id), 1) FROM users),
                    (SELECT last_value FROM users_id_seq)
                ),
                true
            )
            """
        )
    )
    record = await UserRepository(session).get_normal_by_id(user_id)
    if record is None:
        raise RuntimeError("test user seed did not produce a normal user")
    return record
