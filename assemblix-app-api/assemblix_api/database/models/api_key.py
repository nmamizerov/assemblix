"""
API key model for Bearer token authentication
"""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from assemblix_api.enums import APIKeyScope, APIKeyType

from .base import Base, TimestampMixin, UUIDMixin

if TYPE_CHECKING:
    from .project import Project


class APIKey(UUIDMixin, TimestampMixin, Base):
    """
    API keys let users authenticate via Bearer token instead of JWT. Keys are
    bcrypt-hashed and shown only once, at creation.

    Key format: sk_<32 hex chars>

    ``key_type`` decides what a key may call (``enums.APIKeyType``): ``run`` keys only
    reach the run surface, ``manage`` keys have full API access to their project.

    A key belongs either to one project (``project_id``) or to a whole organization
    (``organization_id``) — exactly one of the two is set. An organization key is
    always a ``run`` key and reaches the run surface of every project of that
    organization (``enums.APIKeyScope``).
    """

    __tablename__ = "api_keys"

    # Ownership: a project key has project_id, an organization key has organization_id.
    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="Set for an organization-wide run key; NULL for a project key",
    )

    # Key Info
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="User-defined key name",
    )
    key_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Bcrypt hash of the API key",
    )
    prefix: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        index=True,
        comment="Key prefix for identification (sk_xxxxx...)",
    )

    # Access
    key_type: Mapped[str] = mapped_column(
        String(16),
        default=APIKeyType.RUN.value,
        server_default=APIKeyType.RUN.value,
        nullable=False,
        comment="What the key may do: 'run' (run-only) or 'manage' (full project API access)",
    )

    # Usage Tracking
    last_used_at: Mapped[datetime | None] = mapped_column(
        default=None,
        comment="Timestamp of last key usage",
    )
    request_count: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
        comment="Number of requests made with this key",
    )

    # Status
    is_active: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
        index=True,
        comment="Whether the key is active (can be disabled without deletion)",
    )

    # Relationships
    project: Mapped["Project | None"] = relationship(back_populates="api_keys")

    # Indexes
    __table_args__ = (
        Index("ix_api_keys_project_id_active", "project_id", "is_active"),
        Index("ix_api_keys_prefix", "prefix"),
        CheckConstraint(
            "(project_id IS NULL) <> (organization_id IS NULL)",
            name="ck_api_keys_one_owner",
        ),
        CheckConstraint(
            "organization_id IS NULL OR key_type = 'run'",
            name="ck_api_keys_organization_run_only",
        ),
    )

    @property
    def scope(self) -> APIKeyScope:
        """Whether the key reaches one project or its whole organization."""
        if self.organization_id is not None:
            return APIKeyScope.ORGANIZATION
        return APIKeyScope.PROJECT

    def __repr__(self) -> str:
        return (
            f"<APIKey(id={self.id}, name={self.name}, prefix={self.prefix}, "
            f"type={self.key_type}, active={self.is_active})>"
        )
