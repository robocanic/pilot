"""SQLAlchemy declarative base and shared persistence types."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.dialects.postgresql import ENUM as PostgreSQLEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

def enum_values[EnumValue: StrEnum](enum_type: type[EnumValue]) -> list[str]:
    """Persist StrEnum values rather than Python member names."""
    return [member.value for member in enum_type]


class RecordStatus(StrEnum):
    """Universal soft-deletion state."""

    NORMAL = "normal"
    DELETED = "deleted"


class UserRole(StrEnum):
    """Roles reserved by the Phase 1 identity model."""

    USER = "user"
    ADMIN = "admin"


class Base(DeclarativeBase):
    """Declarative root with deterministic constraint names."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class AuditMixin:
    """Shared soft-deletion and UTC audit columns."""

    status: Mapped[RecordStatus] = mapped_column(
        PostgreSQLEnum(
            RecordStatus,
            name="record_status",
            create_type=False,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=RecordStatus.NORMAL.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
