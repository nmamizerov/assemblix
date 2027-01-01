"""One-time password recovery token."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, UUIDMixin


class PasswordResetToken(UUIDMixin, TimestampMixin, Base):
    """
    A recovery link emailed to a user.

    Only the SHA-256 of the token is stored, so a copy of the table cannot be used
    to reset anyone's password. Using a token deletes its row, and a user has at most
    one: asking again replaces it.
    """

    __tablename__ = "password_reset_tokens"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        comment="SHA-256 hex digest of the token sent by email",
    )
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
