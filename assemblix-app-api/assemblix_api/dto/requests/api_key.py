"""
Pydantic schemas for API key requests.
"""

from __future__ import annotations

from uuid import UUID

from pydantic import Field, model_validator

from assemblix_api.dto.base import DTOModel
from assemblix_api.enums import APIKeyScope, APIKeyType


class CreateAPIKeyRequest(DTOModel):
    """
    Request to create a new API key.
    """

    name: str = Field(
        min_length=1,
        max_length=255,
        description="Human-readable name to identify the API key",
        examples=["Production API Key", "Development Key", "Mobile App Key"],
    )
    project_id: UUID = Field(description="Project ID")
    key_type: APIKeyType = Field(
        default=APIKeyType.RUN,
        description=(
            "What the key may do. 'run' (default): only run published workflows and "
            "voice agents and read the result of a run. 'manage': full API access to "
            "the project (for the MCP server and other trusted automation)."
        ),
        examples=["run", "manage"],
    )
    scope: APIKeyScope = Field(
        default=APIKeyScope.PROJECT,
        description=(
            "How far the key reaches. 'project' (default): only the given project. "
            "'organization': a run-only key for every project of the organization that "
            "owns the given project, including projects created later. Only the "
            "organization owner can create one, and it cannot be a 'manage' key."
        ),
        examples=["project", "organization"],
    )

    @model_validator(mode="after")
    def _organization_keys_are_run_only(self) -> CreateAPIKeyRequest:
        if self.scope is APIKeyScope.ORGANIZATION and self.key_type is not APIKeyType.RUN:
            raise ValueError("An organization-wide key can only be a 'run' key")
        return self
