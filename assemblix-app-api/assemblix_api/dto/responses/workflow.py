from datetime import datetime
from uuid import UUID

from pydantic import Field, field_validator

from assemblix_api.dto.base import DTOModel
from assemblix_api.external.llm.agent_params import InvalidModelOptions, display_model
from assemblix_api.schemas import AgentNode, Edge, Node, StateVariable
from assemblix_api.schemas.agent_options import agent_options


class WorkflowBaseResponse(DTOModel):
    id: UUID = Field(description="Unique identifier of the workflow")
    name: str = Field(description="Human-readable name of the workflow")
    description: str | None = Field(
        default=None,
        description="Optional text description explaining the workflow's purpose",
    )
    is_active: bool = Field(
        description="Whether the workflow is currently active and available for execution"
    )
    is_published: bool = Field(
        description="Whether this workflow has been published as a versioned snapshot"
    )
    is_template: bool = Field(
        description="Whether this workflow is a reusable template that can be cloned"
    )
    created_at: datetime = Field(description="Timestamp when the workflow was created")
    updated_at: datetime = Field(description="Timestamp when the workflow was last modified")
    # Publishing fields
    published_for_workflow_id: UUID | None = Field(
        default=None,
        description="ID of the parent draft workflow this version was published from",
    )
    version: int | None = Field(
        default=None,
        description="Sequential version number assigned when the workflow is published",
    )


class WorkflowVersionInfo(DTOModel):
    id: UUID = Field(description="Unique identifier of this published workflow version")
    version: int = Field(description="Sequential version number of this publication")
    created_at: datetime = Field(description="Timestamp when this version was published")
    is_active: bool = Field(
        description="Whether this version is the currently active published version"
    )


class WorkflowResponse(WorkflowBaseResponse):
    edges: list[Edge] = Field(description="List of directed edges connecting workflow nodes")
    nodes: list[Node] = Field(description="List of all nodes in the workflow graph")
    state: list[StateVariable] = Field(
        description="List of state variable definitions used by the workflow"
    )
    config: dict = Field(
        default_factory=dict,
        description="Workflow-level config object (e.g. the avatar persona under `config.avatar`)",
    )
    # Published versions (only for drafts)
    versions: list[WorkflowVersionInfo] = Field(
        default=[],
        description="Published version history; only populated for draft workflows",
    )

    @field_validator("nodes")
    @classmethod
    def _review_legacy_agents(cls, nodes: list[Node]) -> list[Node]:
        """Mask incompatible settings on a copy, keeping the stored graph intact."""
        for index, node in enumerate(nodes):
            if not isinstance(node, AgentNode):
                continue
            config = node.config
            try:
                agent_options(config)
            except InvalidModelOptions:
                review = config.model_copy(
                    update={
                        "params": {},
                        "response_schema": None,
                        "params_require_review": True,
                        "model": display_model(config.provider.value, config.model),
                        "fallback_models": [
                            fb.model_copy(
                                update={"model": display_model(fb.provider.value, fb.model)}
                            )
                            for fb in config.fallback_models
                        ],
                    }
                )
                nodes[index] = node.model_copy(update={"config": review})
        return nodes
