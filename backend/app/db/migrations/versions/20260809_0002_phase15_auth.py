"""Add local password authentication to users.

Revision ID: 20260809_0002_phase15_auth
Revises: 20260726_0001
Create Date: 2026-08-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "20260809_0002_phase15_auth"
down_revision: str | None = "20260726_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the sensitive hash column and normal-email uniqueness."""
    op.add_column(
        "users",
        sa.Column("password_hash", sa.String(length=512), nullable=True),
    )
    if not context.is_offline_mode():
        bind = op.get_bind()
        duplicate_groups = bind.scalar(
            sa.text(
                """
                SELECT count(*)
                FROM (
                    SELECT lower(email)
                    FROM users
                    WHERE email IS NOT NULL AND status = 'normal'
                    GROUP BY lower(email)
                    HAVING count(*) > 1
                ) AS duplicate_normal_emails
                """
            )
        )
        if duplicate_groups is None or not isinstance(duplicate_groups, int):
            raise RuntimeError("normal email uniqueness preflight did not return a count")
        if duplicate_groups > 0:
            raise RuntimeError(
                f"cannot create normal email unique index: {duplicate_groups} duplicate groups"
            )
    op.create_index(
        "uq_users_normal_email_ci",
        "users",
        [sa.text("lower(email)")],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL AND status = 'normal'"),
    )


def downgrade() -> None:
    """Remove the local password credential from users."""
    op.drop_index("uq_users_normal_email_ci", table_name="users")
    op.drop_column("users", "password_hash")
