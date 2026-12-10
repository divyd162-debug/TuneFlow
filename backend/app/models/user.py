import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, DateTime, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.security import CANONICAL_EMAIL_PG_SQL_LITERAL, RESERVED_EMAIL_TLD_PG_REGEX

if TYPE_CHECKING:
    from app.models.session import Session


class User(Base):
    """Listener or administrator account."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('listener', 'admin')", name="role_valid"),
        CheckConstraint(
            "email = lower(btrim(email)) "
            "AND octet_length(email) = char_length(email) "
            "AND length(email) BETWEEN 3 AND 254 "
            "AND length(split_part(email, '@', 1)) BETWEEN 1 AND 64 "
            "AND length(split_part(email, '@', 2)) BETWEEN 1 AND 253 "
            f"AND email ~ '{CANONICAL_EMAIL_PG_SQL_LITERAL}' "
            f"AND email !~ '{RESERVED_EMAIL_TLD_PG_REGEX}'",
            name="email_normalized",
        ),
        CheckConstraint(
            "length(btrim(display_name)) > 0 AND display_name !~ '^[[:space:]]*$'",
            name="display_name_nonempty",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, server_default="listener")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    sessions: Mapped[list["Session"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="raise"
    )
